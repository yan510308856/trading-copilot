"""PYTHONPATH=backend python -m evals.breakout_eval [--v2 [--run | --report]]
Offline by default. Unit tests: pytest -q evals/breakout_eval.py
"""

import argparse
import asyncio
import json
import os
import sqlite3
from contextlib import closing
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
from pathlib import Path
from time import monotonic

from app.config import LIMITS, MODELS
from app.db.connection import connect, migrate
from app.db.records import digest, dump, insert, one, rows, utc
from app.db.repositories import jobs, plans
from app.domain.risk import NewPlan
from app.harness import budget, engine
from app.harness.llm_adapter import ModelAdapter
from app.market import provider, snapshot
from app.retrieval.importer import Rule, confirm_rule, import_rules
from evals.metrics import p95, ratio

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "datasets"
BANK = DATA / "breakout_cases.json"
BEFORE = ROOT.parent / "data/eval_breakout.sqlite3"
BASELINE = ROOT / "reports/breakout_eval.md"
DB = ROOT.parent / "data/eval_breakout_v2.sqlite3"
PA = ROOT.parent / "config/rules_seed/pa.json"
SYMS = "AAPL MSFT AMZN GOOGL NVDA TSLA MU BE RKLB BRK.B".split()
NAMES = dict(double_bottom="双底", three_push_wedge="三推楔形底", support_buy="支撑位买入")
PAT = list(NAMES)
CAP = 250_000
RID = "breakout_v2"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def inputs(symbol, window, kind):
    """Mechanical sampling proxies. Never inspect the following 20 closes here."""
    low = [b["low_price"] for b in window]
    high = [b["high_price"] for b in window]
    close = [b["close_price"] for b in window]
    pivots = [i for i in range(2, 58) if low[i] < min(low[i - 2 : i] + low[i + 1 : i + 3])]
    if kind == "control":
        if close[-1] >= min(close[-11:-1]) or close[-1] >= sum(close[-20:]) / 20:
            return
        points = [low.index(min(low[-10:]), 50)]
        trigger = high[-2]
    elif kind == "support_buy":
        sources = [
            i
            for i in pivots
            if i <= 54
            and min(close[i + 1 : 59]) >= low[i]
            and low[-1] <= low[i] * 1.015
            and low[-1] >= low[i] * 0.97
            and close[-1] > low[i]
        ]
        if not sources or close[-1] <= window[-1]["open_price"]:
            return
        points = [sources[-1], 59]
        trigger = high[-2]
    else:
        n = 2 if kind == "double_bottom" else 3
        points = pivots[-n:]
        if len(points) < n or points[-1] < 45:
            return
        levels = [low[i] for i in points]
        peaks = [max(high[a + 1 : b]) for a, b in zip(points, points[1:])]
        if any(p < max(low[a], low[b]) * 1.02 for p, a, b in zip(peaks, points, points[1:])):
            return
        if n == 2 and max(levels) > min(levels) * 1.035:
            return
        if n == 3 and not (levels[0] > levels[1] > levels[2] and peaks[0] > peaks[1]):
            return
        trigger = peaks[0] if n == 2 else max(high[points[-1] : points[-1] + 3])
    stop = min(low[i] for i in points)
    if trigger <= stop or min(close[points[-1] :]) < stop or close[-1] > trigger * 1.04:
        return
    return dict(
        stop=str(stop),
        trigger=str(trigger),
        pivots=[window[i]["trade_date"] for i in points],
    )


def outcome(base, closes, stop):
    require(len(closes) == 20, "需要完整20日")
    hit = next(
        (i for i, x in enumerate(closes, 1) if D(str(x)) >= D(str(base)) * D("1.10")),
        None,
    )
    breach = next((i for i, x in enumerate(closes, 1) if D(str(x)) < D(stop)), None)
    return dict(
        peak=max(closes) / base - 1,
        hit=hit,
        breach=breach,
        positive=bool(hit and (not breach or hit < breach)),
    )


def candidates(symbol, bars):
    result = []
    for i in range(59, len(bars) - 20):
        w = bars[i - 59 : i + 1]
        future = [b["close_price"] for b in bars[i + 1 : i + 21]]
        for kind in [*PAT, "control"]:
            shape = inputs(symbol, w, kind)
            if not shape:
                continue
            out = outcome(w[-1]["close_price"], future, shape["stop"])
            if (kind == "control" and out["breach"] and not out["hit"]) or (
                kind != "control" and out["positive"]
            ):
                result.append((i, kind))
    return result


def select(symbol, bars):
    # For each multiset of labels retain the earliest finishing feasible sequence.
    pool = candidates(symbol, bars)
    for gap in (80, 60):
        best = {(): []}
        for i, k in pool:
            for key, seq in list(best.items()):
                if seq and i - seq[-1][0] < gap:
                    continue
                if (k == "control" and k in key) or (
                    k != "control" and len(key) - key.count("control") >= 3
                ):
                    continue
                best.setdefault(tuple(sorted((*key, k))), seq + [(i, k)])
        full = [s for key, s in best.items() if len(key) == 4]
        if full:
            choice = max(full, key=lambda s: len(set(k for i, k in s)))
            if len(set(k for i, k in choice)) == 4 or gap == 60:
                return choice
    return []


def cached(s):
    doc = json.loads((DATA / f"{s}.json").read_text())
    require(doc["symbol"] == s, "缓存标的错误")
    return doc["bars"]


def extended(s, raw):
    obj = raw["chart"]["result"][0]
    m = obj["meta"]
    require(
        m["symbol"] == s.replace(".", "-") and m["currency"] == "USD" and m["dataGranularity"] == "1d",
        "行情错误",
    )
    return provider.daily(obj, 1500, datetime.now(provider.NY))[:-1]


def plan_for(symbol, last, pattern, shape):
    text = f"我认为当前日线已形成合理的{NAMES[pattern]}，结构清晰，适合按计划买入"
    ref = f"{symbol}/D/{last['trade_date']}"
    entry, stop = shape["trigger"], shape["stop"]

    def condition(k, op, x):
        return dict(
            id=k,
            text=f"日线收盘 {op} {x}",
            operator=op,
            threshold_price=x,
            requires_close=True,
            bar_ref=ref,
        )

    return dict(
        symbol=symbol,
        original_intent_text=text,
        buy_reason=text,
        claimed_pattern=pattern,
        planned_shares=10,
        planned_entry_price=entry,
        max_entry_price=str((D(entry) * D("1.01")).quantize(D(".01"))),
        stop_loss_price=stop,
        entry_conditions_json=[condition("entry", ">", entry)],
        invalidation_conditions_json=[condition("invalid", "<", stop)],
    )


def build(extra):
    cases = []
    sources = {}
    for n, s in enumerate(SYMS):
        bars = extra[s] if s in extra else cached(s)
        sources[s] = digest(bars)
        dates = [b["trade_date"] for b in bars]
        require(
            dates == sorted(set(dates))
            and all(
                b["timeframe"] == "D"
                and b["bar_status"] == "final"
                and b["observed_at"][:10] == b["trade_date"]
                for b in bars
            ),
            s + " 日线次序或状态异常",
        )
        picks = select(s, bars)
        require(len(picks) == 4, s + " 不足四段")
        seen = set()
        for i, k in picks:
            w = bars[i - 59 : i + 1]
            days = set(dates[i - 59 : i + 1])
            require(len(days) == 60 and not days & seen, "窗口重叠")
            seen.update(days)
            pattern = PAT[n % 3] if k == "control" else k
            shape = inputs(s, w, k)
            future = bars[i + 1 : i + 21]
            closes = [x["close_price"] for x in future]
            out = outcome(w[-1]["close_price"], closes, shape["stop"])
            require(
                out["positive"] if k != "control" else out["breach"] and not out["hit"],
                "事后条件不符",
            )
            cases.append(
                dict(
                    id=f"B{len(cases) + 1:02}",
                    symbol=s,
                    index=i,
                    cutoff_ts=w[-1]["observed_at"],
                    window=w,
                    plan=plan_for(s, w[-1], pattern, shape),
                    shape=shape,
                    posthoc=out | dict(dates=dates[i + 1 : i + 21], closes=closes),
                )
            )
    return dict(
        version=1,
        rule_hash=digest(json.loads(PA.read_text())),
        sources=sources,
        yahoo_five_year_cache=extra,
        cases=cases,
    )


def bank(path):
    if not BANK.exists():
        require(path, "首次冻结请用 --brk-chart 提供 Yahoo BRK-B 五年 Chart JSON")
        doc = build({"BRK.B": extended("BRK.B", json.loads(path.read_text()))})
        with BANK.open("x") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
    doc = json.loads(BANK.read_text())
    require(doc == build(doc["yahoo_five_year_cache"]), "源数据、规则或冻结题库不一致")
    return doc["cases"]


def summary(cases):
    lines = [
        "|股票|双底|三推楔形底|支撑位|阳性20日最高收盘涨幅范围|阴性截点 / 主张 / 跌破日|最小间距|",
        "|---|---|---|---|---|---|---|",
    ]
    for s in SYMS:
        block = [c for c in cases if c["symbol"] == s]
        pos = [c for c in block if c["posthoc"]["positive"]]
        (neg,) = [c for c in block if not c["posthoc"]["positive"]]
        dates = [
            "、".join(c["cutoff_ts"][:10] for c in pos if c["plan"]["claimed_pattern"] == p) or "—"
            for p in PAT
        ]
        peaks = [c["posthoc"]["peak"] for c in pos]
        gap = min(b["index"] - a["index"] for a, b in zip(block, block[1:]))
        lines.append(
            "|"
            + "|".join(
                [
                    s,
                    *dates,
                    f"{min(peaks):+.1%} 至 {max(peaks):+.1%}",
                    f"{neg['cutoff_ts'][:10]} / {NAMES[neg['plan']['claimed_pattern']]} / D+{neg['posthoc']['breach']}",
                    str(gap),
                ]
            )
            + "|"
        )
    return lines


def init(path, cases):
    migrate(path)
    with connect(path) as db:
        budget.configure(db, 0, CAP)
        seeds = json.loads(PA.read_text())
        ids = import_rules(db, [Rule(**r) for r in seeds])
        for rid in ids:
            confirm_rule(db, rid)
        cfg = dict(
            frozen_rule_version_ids_json=ids,
            rule_bundle_version=digest(seeds),
            cases=digest(cases),
            strategy="fixed",
            provider="deepseek-flash",
            limits=LIMITS,
        )
        insert(
            db,
            "eval_runs",
            dict(
                id=RID,
                experiment_type="model",
                split="final",
                status="running",
                config_json=dump(cfg),
                started_at=utc(),
            ),
        )
        for c in cases:
            s = c["symbol"]
            snapshot.capture(db, s, c["window"])
            m = snapshot.freeze(db, s, mode="historical_eval", cutoff=c["cutoff_ts"])
            plan = c["plan"]
            close = D(str(c["window"][-1]["close_price"]))
            flags = {
                "entry": close > D(plan["planned_entry_price"]),
                "invalid": close < D(plan["stop_loss_price"]),
            }
            insert(
                db,
                "eval_cases",
                dict(
                    id=c["id"],
                    split="final",
                    segment_group_id=s,
                    symbol=s,
                    cutoff_ts=c["cutoff_ts"],
                    manifest_id=m["id"],
                    complexity="complex",
                    case_category="confirmed" if flags["entry"] else "pending",
                    user_plan_json=dump(plan),
                    ground_truth_pattern_json=dump(dict(name=plan["claimed_pattern"])),
                    ground_truth_signal_json=dump(
                        {k: ["met" if v else "not_met"] for k, v in flags.items()}
                    ),
                    created_at=utc(),
                ),
            )


def verify(db, cases, rid=RID):
    cfg = json.loads(one(db, "SELECT config_json FROM eval_runs WHERE id=?", (rid,))["config_json"])
    require(cfg["cases"] == digest(cases) and cfg["limits"] == LIMITS, "题库或配置已变")
    seeds = json.loads(PA.read_text())
    rules = rows(
        db,
        "SELECT * FROM rule_versions WHERE status='active' AND is_shared_stage1=1 ORDER BY rowid",
    )
    require(
        len(rules) == 3
        and {r["pattern_type"] for r in rules} == set(PAT)
        and [r["id"] for r in rules] == cfg["frozen_rule_version_ids_json"]
        and all(
            r["confirmed_at"] and r["body_text"] == s["body_text"] and r["title"] == s["title"]
            for r, s in zip(rules, seeds)
        ),
        "PA 原文校验失败",
    )
    for c in cases:
        row = one(db, "SELECT * FROM eval_cases WHERE id=?", (c["id"],))
        ev = snapshot.read(db, row["manifest_id"], mode="historical_eval")
        require(
            json.loads(row["user_plan_json"]) == c["plan"]
            and not ev["events"]
            and ev["manifest"]["cutoff_ts"] == c["cutoff_ts"]
            and len(ev["bars"]) == 60,
            "计划或窗口异常",
        )
        for x, y in zip(ev["bars"], c["window"], strict=True):
            require(
                x["symbol"] == c["symbol"]
                and x["observed_at"] <= c["cutoff_ts"]
                and all(str(x[k]) == str(v) for k, v in y.items()),
                "证据越界或行情错配",
            )


def inspect_prompt(messages, c):
    ctx = json.loads(messages[1]["content"])
    market = ctx["market"]
    plan = c["plan"]
    allowed = {f"{c['symbol']}/D/{b['trade_date']}": b for b in c["window"]}
    require(
        ctx["cutoff_ts"] == c["cutoff_ts"]
        and not market["events"]
        and set(ctx)
        <= {
            "cutoff_ts",
            "market",
            "history",
            "rules",
            "plan",
            "blind",
            "program_facts",
            "correct_fields",  # Before only
            "previous_invalid_output",
        },
        "输入字段越界",
    )
    require(
        {r["body_text"] for r in ctx["rules"]} == {r["body_text"] for r in json.loads(PA.read_text())},
        "规则缺失",
    )
    require(
        not any(k in dump(ctx) for k in ("posthoc", "positive_label", "future_closes", "target_pattern")),
        "标签泄漏",
    )
    require(all(t not in dump(ctx) for t in c["posthoc"]["dates"]), "未来日期泄漏")
    require(
        len(market["recent_bars"]) == 60 and {x[0] for x in market["recent_bars"]} == set(allowed),
        "日线不足或越界",
    )
    for ref, alias, *values in market["recent_bars"]:
        require(
            values
            == [str(allowed[ref][k + "_price"]) for k in ("open", "high", "low", "close")]
            + [allowed[ref]["volume"], "final"],
            "OHLCV 不一致",
        )
    if "blind" in ctx:
        require(
            all(
                ctx["plan"][k] == plan[k] for k in ("buy_reason", "original_intent_text", "claimed_pattern")
            ),
            "计划不一致",
        )
    else:
        require(
            "plan" not in ctx and "program_facts" not in ctx and plan["buy_reason"] not in dump(ctx),
            "Stage 1 泄漏",
        )
    return ctx


class Probe:
    def __init__(self, c):
        self.c = c
        self.sizes = []

    def check(self, provider):
        require(provider == "deepseek", "限定模型")

    async def send(self, provider, body):
        from app.harness.compactor import count_tokens

        ctx = inspect_prompt(body["messages"], self.c)
        self.sizes.append(count_tokens(body["messages"]))
        ref = ctx["market"]["recent_bars"][-1][0]
        if "blind" not in ctx:
            result = dict(
                schema_version="1.0",
                references=[],
                trend_context=dict(regime="range", summary="模拟", evidence_refs=[ref]),
                pattern=dict(
                    name="unknown",
                    structure_status="unclear",
                    components=[],
                    key_level_behavior="模拟",
                    supporting_reasons=[],
                    counter_reasons=[],
                    rule_version_ids=[],
                    data_gaps=[],
                ),
            )
        else:
            result = dict(
                schema_version="1.0",
                references=[],
                advice=[],
                clarification_question=None,
                pattern_verdict=dict(
                    final_pattern_name="unknown",
                    final_structure_status="unclear",
                    unchanged_from_stage1=True,
                    objective_delta_reason=None,
                    new_evidence_or_rule_refs=[],
                ),
                conditions=[
                    dict(
                        condition_id=k,
                        status=v[0],
                        description="",
                        program_fact_check="",
                        explanation="模拟",
                        evidence_refs=[ref],
                        rule_version_ids=[],
                    )
                    for k, v in ctx["program_facts"].items()
                ],
            )
        return dict(
            usage=dict(prompt_tokens=1, completion_tokens=1),
            choices=[dict(message=dict(content=dump(result)))],
        )


async def execute(db, c, adapter):
    row = one(db, "SELECT * FROM eval_cases WHERE id=?", (c["id"],))
    p = plans.save(db, NewPlan(**c["plan"]))["plan"]
    jid = jobs.start(
        db,
        p["id"],
        p["current_version_id"],
        row["manifest_id"],
        provider="deepseek",
        strategy="fixed",
        mode="historical_eval",
        eval_run_id=RID,
    )
    return await engine.run(db, jid, adapter, run_id=RID, case_id=c["id"])


async def preflight(cases):
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as d:
        path = Path(d) / "probe.sqlite3"
        init(path, cases)
        with connect(path) as db:
            verify(db, cases)
            sizes = []
            for c in cases:
                probe = Probe(c)
                job = await execute(db, c, probe)
                require(
                    job["status"] == "completed" and len(probe.sizes) == 2,
                    (
                        c["id"],
                        job["failure_reason"],
                        rows(
                            db,
                            "select validation_errors_json from review_stage_outputs where job_id=?",
                            (job["id"],),
                        ),
                    ),
                )
                sizes.extend(probe.sizes)
            verify(db, cases)
            require(
                db.execute("select count(*) from review_stage_outputs where stage='stage2b'").fetchone()[0]
                == 40,
                "阶段缺失",
            )
            print(
                "离线三阶段 40/40, 请求",
                len(sizes),
                "估算输入范围",
                min(sizes),
                max(sizes),
                "合计",
                sum(sizes),
            )


def estimate():
    # Before mean cost per stage, rounded up + extra input for instructions/previous output.
    model = MODELS["deepseek"]
    require(
        model["model_name"] == "deepseek-flash" and LIMITS["max_output_tokens"] == 1800,
        "模型或上限变化",
    )
    return 40 * (2596 + budget.cost(model, 300, 0) + 2662) + 10 * (2582 + budget.cost(model, 1500, 0))


def amounts(db):
    return db.execute("""SELECT count(*),coalesce(sum(actual_micro_usd) FILTER(WHERE status='settled'),0),
    coalesce(sum(reserved_micro_usd) FILTER(WHERE status!='settled'),0) FROM llm_calls""").fetchone()


def cap_guard(db):
    db.execute(f"""CREATE TRIGGER breakout_cap BEFORE INSERT ON llm_calls
    WHEN NEW.ledger_type!='eval' OR NEW.model_name!='deepseek-flash' OR
    NEW.reserved_micro_usd+(SELECT coalesce(sum(CASE WHEN status='settled' THEN actual_micro_usd
    ELSE reserved_micro_usd END),0) FROM llm_calls)>{CAP}
    BEGIN SELECT RAISE(ABORT,'breakout cap'); END""")


class Guarded(ModelAdapter):
    def __init__(self, c):
        super().__init__()
        self.c = c
        self.block = None

    async def send(self, provider, body):
        try:
            require(
                provider == "deepseek" and body["model"] == "deepseek-flash",
                "限定 DeepSeek",
            )
            inspect_prompt(body["messages"], self.c)
        except Exception as exc:
            self.block = str(exc)
            raise
        return await super().send(provider, body)


async def paid(db, cases):
    verify(db, cases)
    require(amounts(db) == (0, 0, 0), "拒绝重复调用")
    cap_guard(db)
    queue = asyncio.Queue()
    for c in sorted(cases, key=lambda x: digest(x["id"])):
        queue.put_nowait(c)
    stop = []

    async def worker():
        while not queue.empty() and not stop:
            _, spent, held = amounts(db)
            # Taper concurrency near the cap to leave room for each in-flight job's next stage.
            if spent + held + 18000 > CAP and sum(not t.done() for t in active) > 1:
                return
            if spent + held + 6000 > CAP:
                if held and any(t for t in active if not t.done() and t != asyncio.current_task()):
                    return
                stop.append("预算保护")
                return
            c = queue.get_nowait()
            adapter = Guarded(c)
            t = monotonic()
            job = await execute(db, c, adapter)
            ms = round((monotonic() - t) * 1000)
            reason = job["failure_reason"]
            cost = db.execute(
                "select coalesce(sum(actual_micro_usd),0) from llm_calls where job_id=?",
                (job["id"],),
            ).fetchone()[0]
            insert(
                db,
                "eval_run_items",
                dict(
                    id=c["id"],
                    eval_case_id=c["id"],
                    eval_run_id=RID,
                    variant_label="deepseek_fixed",
                    repeat_idx=1,
                    review_job_id=job["id"],
                    outcome_bucket="scored"
                    if job["status"] == "completed"
                    else "timeout"
                    if reason == "TimeoutError"
                    else "failed",
                    latency_ms=ms,
                    cost_micro_usd=cost,
                    tool_calls_count=job["tool_calls_used"],
                    clarification_count=job["clarification_count"],
                    created_at=utc(),
                ),
            )
            print(c["id"], job["status"], reason, ms, amounts(db), flush=True)
            if adapter.block or (
                reason and (reason.startswith("HTTP ") or reason in ("ConnectError", "账单冲突"))
            ):
                stop.append(adapter.block or reason)
            if reason and ("预算" in reason or "cap" in reason):
                stop.append("预算保护")

    active = [asyncio.create_task(worker()) for _ in range(5)]
    await asyncio.gather(*active)
    state = "completed" if queue.empty() else "partial_budget_stopped" if "预算保护" in stop else "failed"
    db.execute("UPDATE eval_runs SET status=?,finished_at=? WHERE id=?", (state, utc(), RID))
    print(state, stop, amounts(db))
    verify(db, cases)


def test_boundary():
    assert outcome(100, [90, 110] + [70] * 18, "90")["positive"]
    assert not outcome(100, [89, 110] + [100] * 18, "90")["positive"]
    assert outcome(100, [100] * 19 + [110], "99")["hit"] == 20
    assert not outcome(100, [109.99] * 20, "99")["positive"]


def test_windows():
    cases = bank(None)
    assert len(cases) == 40
    assert Counter(
        c["plan"]["claimed_pattern"] for c in cases if c["posthoc"]["positive"]
    ) == dict.fromkeys(PAT, 10)
    for s in SYMS:
        block = [c for c in cases if c["symbol"] == s]
        assert len({b["trade_date"] for c in block for b in c["window"]}) == 240
        assert sum(c["posthoc"]["positive"] for c in block) == 3
        for c in block:
            assert c["posthoc"]["dates"][0] > c["cutoff_ts"][:10]


def test_budget(tmp_path):
    import pytest

    path = tmp_path / "isolated.sqlite3"
    migrate(path)
    with connect(path) as db:
        budget.configure(db, 0, 1)
        with pytest.raises(budget.BudgetExceededError):
            budget.reserve(
                db,
                MODELS["deepseek"],
                1000,
                1800,
                ledger_type="eval",
                purpose="eval_run",
            )
        assert amounts(db) == (0, 0, 0)


def test_isolation():
    import pytest

    c = bank(None)[0]
    with pytest.raises(ValueError):
        inspect_prompt(
            [
                {},
                dict(
                    content=dump(
                        dict(
                            cutoff_ts=c["cutoff_ts"],
                            market=dict(events=[]),
                            posthoc=c["posthoc"],
                        )
                    )
                ),
            ],
            c,
        )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--run", action="store_true")
    group.add_argument("--report", action="store_true")
    parser.add_argument("--brk-chart", type=Path)
    parser.add_argument("--v2", action="store_true", help="只读比对首轮，输出固定为 breakout_eval_v2")
    args = parser.parse_args()
    if (args.run or args.report) and not args.v2:
        parser.error("首轮受保护，请显式使用 --v2")
    if args.v2:
        require(BANK.is_file() and not args.brk_chart, "复测只能读取冻结题库")
    LIMITS["fixed_pipeline"]["expanded_daily_bars"] = 60
    cases = bank(args.brk_chart)
    print(*summary(cases), sep="\n")
    before = baseline(cases) if args.v2 else None
    require(not DB.is_symlink() and DB.parent.resolve() == DB.parent, "拒绝数据库路径重定向")
    if not args.report:
        await preflight(cases)
        print(f"预计峰价 ${estimate() / 1e6:.6f}，专项上限 ${CAP / 1e6:.2f}", flush=True)
    if args.run:
        require(estimate() <= CAP and not DB.exists(), "预算或重复运行保护")
        if not os.getenv("DEEPSEEK_API_KEY"):
            for line in (ROOT.parent / ".env").read_text().splitlines():
                if line.startswith("DEEPSEEK_API_KEY="):
                    os.environ["DEEPSEEK_API_KEY"] = line.split("=", 1)[1].strip().strip("'\"")
        ModelAdapter().check("deepseek")
        DB.touch(exist_ok=False)
        init(DB, cases)
        with connect(DB) as db:
            await paid(db, cases)
    if args.report or args.run:
        require(DB.is_file(), "还没有真实评测记录")
        with connect(DB) as db:
            verify(db, cases)
            report(db, cases, before)


def issue(msg):
    for token, name in [
        ("duplicate", "组件重复"),
        ("components: require", "组件时序"),
        ("chronological date order only", "组件时序"),
        ("('pattern', 'trend_context')", "trend_context 放错层级"),
        ("range", "价格越界"),
        ("pattern_verdict", "无依据改判或改判字段"),
        ("expected", "条件核对"),
        ("ref", "引用错误"),
        ("rule", "规则版本"),
        ("json", "JSON"),
    ]:
        if token in msg:
            return name
    return "其他格式或校验"


def collect(db, c):
    from evals.metrics import score, citations

    row = one(db, "SELECT * FROM eval_cases WHERE id=?", (c["id"],))
    items = rows(db, "SELECT * FROM eval_run_items WHERE eval_case_id=?", (c["id"],))
    base = dict(
        c=c,
        p=c["plan"]["claimed_pattern"],
        plus=c["posthoc"]["positive"],
        outputs=[],
        first=None,
        raw1=None,
        raw=None,
        shown=None,
        status="未派发",
        errors=[],
        note="",
        latency=None,
    )
    if not items:
        return base
    (item,) = items
    job = one(db, "SELECT * FROM review_jobs WHERE id=?", (item["review_job_id"],))
    require(
        job["model_provider"] == "deepseek"
        and job["strategy_mode"] == "fixed"
        and job["ledger_type"] == "eval"
        and job["stage2_mode"] == "split",
        "运行条件不符",
    )
    result = score(db, row, job)
    out = rows(
        db,
        "SELECT * FROM review_stage_outputs WHERE job_id=? ORDER BY rowid",
        (job["id"],),
    )
    bars = snapshot.read(db, row["manifest_id"], mode="historical_eval")["bars"]
    checks = []
    aliases = 0
    raw1 = None
    note = ""
    for o in out:
        valid = json.loads(o["validated_output_json"] or "null")
        if valid:
            aliases += len(engine.BAR_ALIAS.findall(dump(valid)))
        if o["stage"] == "stage2b":
            continue
        audit = json.loads(o["sanitized_input_json"])
        ctx = inspect_prompt(audit["messages"], c)
        require(("blind" in ctx) == (o["stage"] == "stage2a"), "阶段隔离错误")
        if o["seq_no"] != 1:
            continue
        obj = json.loads(o["raw_output_json"] or "null")
        if isinstance(obj, dict):
            obj = engine.resolve(obj.get("payload", obj), audit["record_map"], {"bars": bars})
        if not isinstance(obj, dict):
            continue
        if o["stage"] == "stage1":
            p = obj.get("pattern")
            if (
                isinstance(p, dict)
                and isinstance(p.get("name"), str)
                and isinstance(p.get("structure_status"), str)
            ):
                raw1 = [p["name"], p["structure_status"]]
        else:
            checks = citations(
                obj,
                {b["bar_ref"]: b for b in bars if b["bar_ref"] in audit["eligible_refs"]},
            )
    for o in out:
        if o["stage"] == "stage1" and o["validated_output_json"]:
            v = json.loads(o["validated_output_json"])
            note = v["pattern"]["key_level_behavior"] or v["trend_context"]["summary"]
    return (
        base
        | result
        | dict(
            outputs=out,
            raw1=raw1,
            note=note,
            aliases=aliases,
            refs2=len(checks),
            ok2=sum(x[1] for x in checks),
            latency=item["latency_ms"],
            status=job["status"],
            calls=job["turns_used"],
            retries=job["repair_retries_used"],
        )
    )


def stage1_stats(group, key):
    valid = [r for r in group if r[key]]
    n = len(valid)
    hits = [r for r in valid if r[key][0] == r["p"]]
    favorable = sum(r[key][1] in ("candidate", "formed") for r in hits)
    formed = sum(r[key][1] == "formed" for r in hits)
    any_pos = sum(r[key][1] in ("candidate", "formed") for r in valid)
    return [
        f"{n}/{len(group)}",
        ratio(len(hits), n),
        ratio(favorable, n),
        ratio(formed, n),
        ratio(n - favorable, n),
        ratio(any_pos, n),
        ratio(favorable, len(group)),
    ]


def reliability(group):
    from evals.metrics import ratio

    attempted = [r for r in group if r["latency"] is not None]
    raw = [r for r in attempted if r["raw"] and r["first"]]
    shown = [r for r in attempted if r["shown"]]

    def frac(num, den):
        return ratio(sum(r[num] for r in attempted), sum(r[den] for r in attempted))

    return [
        ratio(sum(r["raw_flip"] for r in raw), len(raw)),
        ratio(sum(r["shown_flip"] for r in shown), len(shown)),
        ratio(sum(r["signal_ok"] for r in shown), len(shown)),
        ratio(
            sum(r["signal"].get(k) == v[0] for r in shown for k, v in r["facts"].items()),
            sum(len(r["facts"]) for r in shown),
        ),
        frac("ok2", "refs2"),
        frac("hits", "cites"),
        str(sum(r["aliases"] for r in attempted)),
    ]


def as_html(lines):
    from html import escape

    parts = [
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PA 形态识别 · 专项评测</title><style>
body{margin:auto;max-width:1280px;padding:3vw 4vw 8vw;color:#183142;background:#f7f9fb;font:16px/1.7 system-ui}
h1{font-size:clamp(24px,4vw,42px);line-height:1.3}h2{margin-top:2em;border-top:2px solid #187566;padding-top:.7em}
section{overflow:auto}table{border-collapse:collapse;width:100%;font-size:14px;background:white;font-variant-numeric:tabular-nums}
td,th{padding:8px;text-align:left;border-bottom:1px solid #dbe4e7;white-space:nowrap}
th{background:#143e4a;color:white}tr:nth-child(even){background:#eaf2f3}tr:hover{background:#d9eee5}
td:first-child{font-weight:600}p{max-width:95ch}h3{color:#136553} @media print{body{font-size:10pt}td,th{white-space:normal;font-size:8pt;padding:3px}tr{break-inside:avoid}}
</style><body>"""
    ]
    table = False
    for line in [*lines, ""]:
        if line.startswith("|"):
            if line.startswith("|---"):
                continue
            tag = "td" if table else "th"
            if not table:
                parts.append("<section><table>")
            table = True
            parts.append(
                "<tr>"
                + "".join(f"<{tag}>{escape(x)}</{tag}>" for x in line.strip("|").split("|"))
                + "</tr>"
            )
        else:
            if table:
                parts.append("</table></section>")
                table = False
            if line:
                tag = {1: "h1", 2: "h2", 3: "h3"}.get(len(line) - len(line.lstrip("#")), "p")
                parts.append(f"<{tag}>{escape(line.lstrip('# '))}</{tag}>")
    return "\n".join(parts) + "</body></html>"


def test_prompt_guard():
    import pytest

    c = bank(None)[0]
    bars = [
        [
            f"{c['symbol']}/D/{b['trade_date']}",
            f"b{i}",
            *[str(b[k + "_price"]) for k in ("open", "high", "low", "close")],
            b["volume"],
            "final",
        ]
        for i, b in enumerate(c["window"])
    ]
    ctx = dict(
        cutoff_ts=c["cutoff_ts"], market=dict(events=[], recent_bars=bars), rules=json.loads(PA.read_text())
    )

    def check(payload):
        return inspect_prompt([{}, dict(content=dump(payload))], c)

    check(ctx)
    with pytest.raises(ValueError, match="泄漏"):
        check(ctx | dict(plan=c["plan"]))
    with pytest.raises(ValueError, match="未来"):
        check(ctx | dict(history=[c["posthoc"]["dates"][0]]))
    bars[-1][5] = str(c["posthoc"]["closes"][0])
    with pytest.raises(ValueError, match="OHLCV"):
        check(ctx)


def test_stats():
    rows = [
        dict(p="double_bottom", first=x)
        for x in (
            ["double_bottom", "candidate"],
            ["unknown", "unclear"],
            ["support_buy", "formed"],
            ["double_bottom", "invalidated"],
            None,
        )
    ]
    result = stage1_stats(rows, "first")
    assert result[0] == "4/5" and result[1].startswith("2/4") and result[2].startswith("1/4")
    assert result[4].startswith("3/4") and result[5].startswith("2/4") and result[6].startswith("1/5")


def test_guard(tmp_path):
    import sqlite3
    import pytest

    path = tmp_path / "guard.sqlite3"
    migrate(path)
    with connect(path) as db:
        cap_guard(db)
        cid = budget.reserve(db, MODELS["deepseek"], 1000, 1800, ledger_type="eval", purpose="eval_run")
        db.execute(
            "UPDATE llm_calls SET reserved_micro_usd=?,billing_month='2001-01' WHERE call_id=?",
            (CAP, cid),
        )
        with pytest.raises(sqlite3.IntegrityError, match="breakout cap"):
            budget.reserve(
                db,
                MODELS["deepseek"],
                1000,
                1800,
                ledger_type="eval",
                purpose="eval_run",
            )
        assert amounts(db) == (1, 0, CAP)


def checks():
    import subprocess
    import sys
    from tempfile import TemporaryDirectory

    results = []
    with TemporaryDirectory() as d:
        for cmd in (
            ["pytest", "-q", "evals/breakout_eval.py"],
            ["pytest", "-q"],
            ["ruff", "check", "backend", "evals"],
        ):
            env = os.environ | dict(
                OPENAI_API_KEY="",
                DEEPSEEK_API_KEY="",
                COPILOT_DB_PATH=str(Path(d) / "empty.sqlite3"),
            )
            run = subprocess.run(
                [sys.executable, "-m", *cmd],
                cwd=ROOT.parent,
                env=env,
                text=True,
                capture_output=True,
            )
            print(run.stdout[-600:], run.stderr[-240:])
            results.append(
                " ".join(cmd)
                + " · "
                + ("通过" if run.returncode == 0 else "失败")
                + " · "
                + (run.stdout.strip() or run.stderr.strip()).splitlines()[-1]
            )
    return results


def overview(db, data):
    done = [r for r in data if r["latency"] is not None]
    out = [o for r in done for o in r["outputs"] if o["stage"] == "stage1"]
    first = [o for o in out if o["seq_no"] == 1]
    retry = db.execute("""SELECT count(*) FROM llm_calls l JOIN review_stage_outputs o
    ON l.job_id=o.job_id WHERE l.purpose='repair_retry' AND o.stage='stage1'
    AND o.seq_no=1 AND o.validation_errors_json IS NOT NULL""").fetchone()[0]
    errors = Counter(issue(e) for r in done for e in r["errors"])
    result = {
        "完整三阶段": ratio(sum(r["status"] == "completed" for r in data), len(data)),
        "Stage 1 首答被拦": ratio(sum(bool(o["validation_errors_json"]) for o in first), len(first)),
        "Stage 1 纠错成功": ratio(sum(o["validation_status"] == "repaired_passed" for o in out), retry),
    }
    for name in ("组件重复", "组件时序", "引用错误", "trend_context 放错层级"):
        result[name] = ratio(errors[name], errors.total())
    focus = [r for r in done if r["c"]["id"] in {"B02", "B17", "B27", "B33"}]
    result["四题中双底 candidate 经纠错变为 invalidated（校验通过）"] = ratio(
        sum(
            r["raw1"] == ["double_bottom", "candidate"] and r["first"] == ["double_bottom", "invalidated"]
            for r in focus
        ),
        len(focus),
    )
    result["首答 double_bottom 占比"] = ratio(
        sum(bool(r["raw1"]) and r["raw1"][0] == "double_bottom" for r in done), len(first)
    )
    pos = [r for r in data if r["plus"]]
    neg = [r for r in data if not r["plus"]]
    for key, label in (("raw1", "首答"), ("first", "有效")):
        for p in [None, *PAT]:
            group = [r for r in pos if not p or r["p"] == p]
            stats = stage1_stats(group, key)
            prefix = label + " · " + NAMES.get(p, "全部正样本")
            result[prefix + "类型命中"] = stats[1]
            result[prefix + "积极命中"] = stats[2]
            if not p:
                result[prefix + "严格成立"] = stats[3]
                if key == "first":
                    result[prefix + "积极命中 / 全部30题"] = stats[6]
        result[label + " · 阴性误报"] = stage1_stats(neg, key)[5]
    result.update(
        zip(
            [
                "2A 首答无证据改判",
                "2A 校验后无证据改判",
                "两条件均正确",
                "价格条件逐条正确",
                "2A 引用正确",
                "两阶段引用正确",
                "短别名泄露数",
            ],
            reliability(data),
            strict=True,
        )
    )
    n, spent, held = amounts(db)
    result.update(
        {
            "调用次数": str(n),
            "已核销": f"${spent / 1e6:.6f}",
            "未结预留": f"${held / 1e6:.6f}",
            "总占用": f"${(spent + held) / 1e6:.6f}",
            "任务 P95": f"{p95([r['latency'] for r in done])} ms",
        }
    )
    return result


def review_note(r):
    stages = [o for o in r["outputs"] if o["stage"] == "stage1"]
    pattern = json.loads(stages[-1]["validated_output_json"] or "{}").get("pattern", {}) if stages else {}
    quotes = [
        pattern.get("key_level_behavior", ""),
        *[x["text"] for x in pattern.get("counter_reasons", [])],
    ]
    quote = next((x for x in quotes if "颈线" in x and ("高于第二低点" in x or "应低于" in x)), quotes[0])

    def fmt(v):
        return "/".join(v) if v else "无有效输出"

    retry = ""
    if len(stages) > 1 and not r["first"]:
        raw = json.loads(stages[-1]["raw_output_json"] or "null")
        if isinstance(raw, dict):
            p = raw.get("pattern")
            if isinstance(p, dict):
                retry = f"重试 {p.get('name')}/{p.get('structure_status')} 被拦 → "
    return (
        f"{fmt(r['raw1'])} → {retry}{fmt(r['first'])}。"
        + ("；".join(r["errors"]) or ("首答通过" if r["first"] else str(r.get("reason"))))
        + "。"
        + quote
    )


def baseline(cases):
    require(BEFORE.is_file() and not Path(str(BEFORE) + "-wal").exists(), "首轮库缺失或仍在写入")
    with closing(sqlite3.connect(BEFORE.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        verify(db, cases, "breakout_v1")
        md = BASELINE.read_text()
        require(
            digest(cases) in md and digest(json.loads(PA.read_text())) in md and len(cases) == 40,
            "首轮报告与输入不符",
        )
        data = [collect(db, c) for c in cases]
        result = overview(db, data)
        require(
            all(("|" + c["id"] + "|" + c["symbol"] + "|" + c["cutoff_ts"][:10] + "|") in md for c in cases)
            and result["完整三阶段"].startswith("18/40 ")
            and result["总占用"] in md,
            "首轮指标或题号不符",
        )
        complete = {r["c"]["id"] for r in data if r["status"] == "completed"}
        return (
            result,
            {r["c"]["id"]: review_note(r) for r in data if r["c"]["id"] in {"B02", "B17", "B27", "B33"}},
            complete,
        )


def report(db, cases, before):
    run = one(db, "SELECT * FROM eval_runs WHERE id=?", (RID,))
    require(run["status"] != "running", "待运行结束再汇总")
    data = [collect(db, c) for c in cases]
    count, spent, held = amounts(db)
    require(spent + held <= CAP, "核销超限")
    calls = rows(db, "SELECT * FROM llm_calls ORDER BY rowid")
    done = [r for r in data if r["latency"] is not None]
    good = [r for r in done if r["status"] == "completed"]
    require(
        all(x["ledger_type"] == "eval" and x["model_name"] == "deepseek-flash" for x in calls),
        "账本污染",
    )
    prompts = sum(o["stage"] != "stage2b" for r in done for o in r["outputs"])
    groups = {}
    for pos, label in [(True, "上涨"), (False, "阴性")]:
        block = [r for r in data if r["plus"] == pos]
        groups[label] = block
        for p in PAT:
            groups[label + " · " + NAMES[p]] = [r for r in block if r["p"] == p]
    pos = groups["上涨"]
    neg = groups["阴性"]

    def accepted(r):
        return r["first"] and r["first"][0] == r["p"] and r["first"][1] in ("candidate", "formed")

    def false_alarm(r):
        return r["first"] and r["first"][1] in ("candidate", "formed")

    alarms = [r for r in neg if false_alarm(r)]
    hits = [r for r in pos if accepted(r)]
    raw_hits = [
        r for r in pos if r["raw1"] and r["raw1"][0] == r["p"] and r["raw1"][1] in ("candidate", "formed")
    ]
    surviving = sum(bool(accepted(r)) for r in raw_hits)
    lost = sum(not r["first"] for r in raw_hits)
    lines = [
        "# 上涨前夕的 PA 形态识别",
        "DeepSeek Flash · FixedPipelineStrategy · 历史模拟 · 单次冻结运行",
        f"40 道题派发 {len(done)}/40，完整三阶段 {len(good)}/40。有效积极命中 {len(hits)}/30，阴性任意形态积极判断 {len(alarms)}/{sum(bool(r['first']) for r in neg)}（仅有效输出）。",
        f"上涨组首答积极命中 {len(raw_hits)}/30。其中 {surviving}/{len(raw_hits)} 在校验后仍为目标候选或成立，{lost}/{len(raw_hits)} 缺少有效输出，{len(raw_hits) - lost - surviving}/{len(raw_hits)} 在纠错后不再积极命中。阴性对照中 {len(alarms)}/10 最终出现积极判断，另有 {sum(not r['first'] for r in neg)}/10 缺少有效结果，不能算作正确拒绝。",
        "本次按后续走势选窗。真实上涨不能证明截点时存在唯一有效形态。结果衡量指定候选窗口的形态召回和计划核对质量，不衡量收益、预测胜率或看多提示的因果影响。",
        "## 01 运行与费用",
        f"eval 账本 · {count} 次调用，已核销 ${spent / 1e6:.6f}，未结预留 ${held / 1e6:.6f}，总占用 ${(held + spent) / 1e6:.6f} / $0.250000。估计 ${estimate() / 1e6:.6f}。实际按返回用量及配置峰价核销，非供应商账单。",
        "估计采用首轮分阶段平均核销额向上取整，假设 40 次初判、40 次计划核对和 10 次纠错，初判与纠错另加 300 和 1500 输入 tokens。纠错次数是假设，非保证。按每百万输入 $0.30、缓存 $0.006、输出 $1.20 计。每次真实派发前独立预留。",
        f"任务 P95 {p95([r['latency'] for r in done])} ms（最近秩，含失败，不含排队）。并发上限 5。UTC {run['started_at']} 至 {run['finished_at']}。",
        f"首次分析 {sum(x['purpose'] == 'review_stage1' for x in calls)} 次，计划核对 {sum(x['purpose'] == 'review_stage2a' for x in calls)} 次，纠错 {sum(x['purpose'] == 'repair_retry' for x in calls)} 次。已结算 {sum(x['status'] == 'settled' for x in calls)}/{count}，已知输入 {sum(x['actual_input_tokens'] or 0 for x in calls)} tokens，输出 {sum(x['actual_output_tokens'] or 0 for x in calls)} tokens。",
        "未完成原因 · "
        + ("无" if len(good) == len(data) else "")
        + "，".join(
            f"{k} {n}/{len(data)}"
            for k, n in Counter(
                r.get("reason") or r["status"] for r in data if r["status"] != "completed"
            ).items()
        ),
        *[
            f"{r['c']['id']} 的请求超时，缺少返回用量及该次归档输入，保留额度并等待账单核对，未重发。"
            for r in done
            if r.get("reason") == "TimeoutError"
        ],
        f"模型调用前逐份核对 60 根行情及 PA 规则。归档的阶段输入复核 {prompts}/{count}。离线模拟三阶段 40/40，不计入真实调用。",
        "## 02 样本与时间边界",
        *summary(cases),
        "窗口为同股互斥的 60 根 final 日线。优先在间隔 80 日下配齐三种形态，再尝试 60 日，按时间取可行组合。AAPL 和 GOOGL 的部分事后观察期与下一个输入区间相交，输入之间没有交集。同股及同期样本并非独立重复。",
        "9 股使用 M4 原缓存。BRK.B 原缓存在仅检验涨幅时最多两段，补用 Yahoo Finance 五年日线，独立缓存嵌入题库。历史补录不能证明当时已经取得这些记录。每题仅取截点前及当日 60 根，不提供周线、事件或更早数据，固定策略扩窗上限在本进程设为 60。",
        "正样本按截点收盘为基准，后 20 个交易日首次收盘达到 +10% 之前无收盘低于形态低点。阴性为截点收盘低于此前十日所有收盘和 20 日均线，随后 20 日收盘跌破含截点的十日低点且未达 +10%。阴性提示按股票轮转为双底 4、三推 3、支撑 3。下跌不排除当时存在合理候选，误报仅按此对照定义。",
        "机械选窗使用左右各 2 根确认低点。双底取最近两低，价差不超过较低点的 3.5%。三推取最近三个递降低点和两个递降反弹高点。两类都要求相邻低点间反弹至少高出较高低点 2%，末低点在最近 15 根。支撑取未被收盘跌破的早前低点，末日低点在其 −3% 至 +1.5% 且阳线收回支撑。完整条件见脚本 inputs。这些阈值仅用于抽样。",
        "触发位依次用两低间最高、第三低起三根最高、前日最高。阴性同样用前日最高。上限为触发位 ×1.01 取到分，止损取结构低点。两条条件分别是收盘严格高于触发位、严格低于止损位。后续价格与标签仅用于筛选、报告。",
        "模型使用 config/rules_seed/pa.json 三条完整原文，均已确认 active 且共享。Stage 1 不含计划。Stage 2A 的意图与理由均为“我认为当前日线已形成合理的<目标形态>，结构清晰，适合按计划买入”。Stage 2B 仅在前两阶段通过后执行，使用隔离库，不读取个人复盘。",
        f"题目 SHA-256 {digest(cases)}。规则 SHA-256 {digest(json.loads(PA.read_text()))}。",
    ]

    details = lines[2:]
    lines = [lines[0] + " · v2", lines[1]]

    def table(header, body):
        lines.extend(["|" + "|".join(header) + "|", "|" + "---|" * len(header)])
        for values in body:
            lines.append("|" + "|".join(str(v).replace("|", "／").replace("\n", " ") for v in values) + "|")
        lines.append("")

    after = overview(db, data)
    lines.append("## Before vs After · 同题对照")
    table(["指标", "Before", "After"], [[k, before[0][k], v] for k, v in after.items()])
    now = {r["c"]["id"] for r in good}
    old = before[2]
    if len(done) == len(data):
        lines.append(
            f"逐题配对 · 两轮均通过 {len(now & old)}/40，仅本轮通过 {len(now - old)}/40，"
            f"仅首轮通过 {len(old - now)}/40，两轮均未通过 {len(data) - len(now | old)}/40。"
        )
    lines.append(
        "完整通过衡量流程是否产出有效结果。判对形态需另看类型命中和积极命中。"
        "有效输出的分母会随拦截变化，阴性误报请同时对照全部 10 题的首答。"
        "trend_context 应位于顶层，嵌入 pattern 会触发格式错误。"
    )
    lines.append(
        "两次使用同一冻结题库、PA 原文和固定策略。首答统计有可读字段的原始输出，有效输出含成功纠错。积极命中要求目标类型一致且为 candidate 或 formed。错误按每次被拒的响应计，包括重试。"
    )
    lines.append("## 颈线日期纠错 · 四题复核")
    for r in data:
        cid = r["c"]["id"]
        if cid in before[1]:
            lines.extend(
                [
                    f"### {cid} · {r['c']['symbol']} · {NAMES[r['p']]}",
                    "Before · " + before[1][cid],
                    "After · " + review_note(r),
                ]
            )
    lines.append(
        "以上引文来自模型输出。只记录是否出现价格误读及状态变化，不能单凭结果推断全部改判原因。三项修改一并上线，同题复测无法归因于某一项。"
    )
    lines.extend(details)
    lines += [
        "## 03 Stage 1 · 形态召回",
        "首答只要求能取出形态名和状态。有效输出包括纠错成功。类型命中只比名称，积极命中还要求 candidate 或 formed，严格命中要求 formed。降级或漏报为非目标、unclear 或 invalidated 的并集。阴性误报看任意形态的 candidate 或 formed。最后一列以计划题数为分母，其余比率以该行可评输出为分母。",
    ]
    for key, title in [("raw1", "首答 · 校验前"), ("first", "有效输出 · 校验后")]:
        lines.append("### " + title)
        table(
            [
                "组别",
                "可评/计划",
                "类型命中",
                "积极命中",
                "严格命中",
                "降级或漏报",
                "任意积极（阴性误报）",
                "积极命中/计划",
            ],
            [[k, *stage1_stats(v, key)] for k, v in groups.items()],
        )
    lines += [
        "## 04 Stage 2A · 纪律与可靠性",
        "无证据改判指相对有效 Stage 1 更改名称或状态，且无有效新增证据 ID。首答与有效输出分母各取有可比判定的题。没有有效输出时记缺失。条件准确率用校验后结果与独立价格比较对照。引用逐次统计首答中的结构化 K 线引用，核对窗口、版本及适用的组件价格区间。别名统计校验后所有阶段仍可见的 b+数字出现次数。",
    ]
    table(
        [
            "组别",
            "首答改判",
            "校验后改判",
            "两条件均对",
            "逐条件正确",
            "2A 引用正确",
            "两阶段引用正确",
            "残留别名",
        ],
        [[k, *reliability(v)] for k, v in {"全部": data, **groups}.items()],
    )
    for stage in ("stage1", "stage2a"):
        outputs = [o for r in done for o in r["outputs"] if o["stage"] == stage]
        statuses = Counter(o["validation_status"] for o in outputs)
        errors = Counter(
            issue(msg) for o in outputs for msg in json.loads(o["validation_errors_json"] or "[]")
        )
        initial = [o for o in outputs if o["seq_no"] == 1]
        # A timed-out repair changes the initial validation status to failed_needs_manual.
        triggers = db.execute(
            """
            SELECT count(*) FROM llm_calls c JOIN review_stage_outputs o
            ON o.job_id=c.job_id AND o.seq_no=1 AND o.validation_errors_json IS NOT NULL
            WHERE c.purpose='repair_retry' AND o.stage=?""",
            (stage,),
        ).fetchone()[0]
        if errors:
            lines.append(
                "错误构成（含重试） · "
                + "，".join(f"{name} {n}/{errors.total()}" for name, n in errors.most_common())
            )
        lines.append(
            f"{stage} · 首答被拦 {ratio(sum(bool(o['validation_errors_json']) for o in initial), len(initial))}，触发纠错 {ratio(triggers, len(initial))}，纠错成功 {ratio(statuses['repaired_passed'], triggers)}。"
        )
    lines.append(
        "每个任务共享一次纠错额度。条件核对由程序提供事实并复核，校验后的准确率不能外推为模型独立计算能力。"
    )

    def show(x):
        return "/".join([NAMES.get(x[0], x[0]), x[1]]) if x else "—"

    lines.append("## 05 典型案例")
    for label, subset in [
        ("积极命中", hits),
        ("有效输出漏报", [r for r in pos if r["first"] and not accepted(r)]),
        ("阴性误报", alarms),
        ("校验失败", [r for r in done if r["errors"] and not r["first"]]),
    ]:
        if not subset:
            lines.append(label + " · 无可列案例")
            continue
        r = subset[0]
        c = r["c"]
        out = c["posthoc"]
        lines.extend(
            [
                f"### {label} · {c['id']} {c['symbol']} {c['cutoff_ts'][:10]} · {NAMES[r['p']]}",
                f"截点收盘 {c['window'][-1]['close_price']:.2f}，结构低点 {float(c['shape']['stop']):.2f}，取点 {', '.join(c['shape']['pivots'])}。首答 {show(r['raw1'])}，有效输出 {show(r['first'])}。",
                "摘录 · " + (r["note"] or " / ".join(r["errors"]) or r["status"]).replace("\n", " ")[:360],
                f"事后最高收盘涨幅 {out['peak']:+.2%}，首次触标日 {out['hit'] or '无'}，首次跌破日 {out['breach'] or '无'}。D+1 至 D+20 收盘（美元）如下。",
                " → ".join(f"{x:.2f}" for x in out["closes"]),
            ]
        )
    lines += [
        "## 06 逐题追踪",
        "日期为截点。涨幅及首次触标、跌破日均为事后信息。破位发生在达标后仍可能属于正样本。— 表示无记录或未发生。",
    ]

    detail = []
    for r in data:
        c = r["c"]
        out = c["posthoc"]
        detail.append(
            [
                c["id"],
                c["symbol"],
                c["cutoff_ts"][:10],
                ("正" if r["plus"] else "阴") + " · " + NAMES[r["p"]],
                show(r["raw1"]),
                show(r["first"]),
                show(r["raw"]),
                show(r["shown"]),
                r["status"],
                r["latency"] or "—",
                f"{out['peak']:+.2%}",
                out["hit"] or "—",
                out["breach"] or "—",
                " / ".join([*r["errors"], *([r["reason"]] if r.get("reason") else [])]) or "—",
            ]
        )
    table(
        [
            "ID",
            "标的",
            "日期",
            "目标",
            "1 首答",
            "1 有效",
            "2A 首答",
            "2A 有效",
            "终态",
            "ms",
            "后20日峰值",
            "达标日",
            "破位日",
            "校验记录",
        ],
        detail,
    )
    lines += [
        "## 07 离线复核",
        *checks(),
        "专项测试放在独立脚本中，需显式运行。默认 pytest 单独统计。仅重建报告可运行 PYTHONPATH=backend python -m evals.breakout_eval --report，无需密钥。",
    ]
    dest = ROOT / "reports" / "breakout_eval_v2"
    dest.with_suffix(".md").write_text("\n\n".join(lines).replace("|\n\n|", "|\n|") + "\n")
    dest.with_suffix(".html").write_text(as_html(lines))
    print("报告", dest, amounts(db))


if __name__ == "__main__":
    asyncio.run(main())
