"""Phase 3. Default to offline preflight. Only --paid can send Stage 1 requests."""

import argparse
import asyncio
import json
import os
from collections import Counter
from itertools import combinations
from tempfile import TemporaryDirectory
from time import monotonic
from pathlib import Path

from app.config import MODELS, LIMITS
from app.db.connection import connect, migrate
from app.db.records import digest, dump, insert, one, utc
from app.db.repositories import jobs, plans
from app.domain.risk import NewPlan
from app.domain.swings import swings
from app.harness import engine, budget
from app.harness.llm_adapter import ModelAdapter
from app.market import snapshot
from app.rag.embeddings import LocalEmbeddingProvider
from app.rag.query import build_query, extract_features
from app.rag.retriever import Retriever
from app.rag.stage1 import RagConfig, STATIC_IDS
from app.retrieval.importer import Rule, confirm_rule, import_rules
from evals.breakout_eval import BANK, PA, ROOT, require

SUBSET = ROOT / "datasets/pa_stage1_ablation_20.json"
DB = ROOT.parent / "data/eval_rag_phase3.sqlite3"
OUT = ROOT / "reports/rag_stage1_ablation"
CAP = 350_000
RID = "rag_stage1_v3"
MODES = dict(A="off", B="static", C="hybrid_rrf", O="oracle", D="hybrid_rerank")
KINDS = ("double_bottom", "three_push_wedge", "support_buy", "control")


def stratum(c):
    # The frozen bank uses one pivot for controls, two for a pair or a last-day test.
    p = c["shape"]["pivots"]
    return {
        1: "control",
        2: "support_buy" if p[-1] == c["cutoff_ts"][:10] else "double_bottom",
        3: "three_push_wedge",
    }[len(p)]


def select():
    source = json.loads(BANK.read_text())["cases"]
    symbols = sorted({c["symbol"] for c in source})
    require(len(symbols) == 10 and len(source) == 40, "bank changed")

    # First feasible assignment in a fixed hash order, independent of returns and model outputs.
    def pick(i, remaining):
        if i == len(symbols):
            return []
        choices = (c for c in source if c["symbol"] == symbols[i])
        for pair in sorted(
            combinations(choices, 2), key=lambda p: digest([c["id"] for c in p])
        ):
            left = remaining.copy()
            left.subtract(stratum(c) for c in pair)
            if min(left.values()) >= 0 and max(left.values()) <= len(symbols) - i - 1:
                tail = pick(i + 1, left)
                if tail is not None:
                    return [*pair, *tail]

    chosen = pick(0, Counter(dict.fromkeys(KINDS, 5)))
    return sorted(chosen, key=lambda c: digest(c["window"]))


def market(c):
    bars = [
        b | dict(bar_ref=f"{c['symbol']}/D/{b['trade_date']}", id=str(i))
        for i, b in enumerate(c["window"])
    ]
    require(
        len(bars) == 60
        and all(
            b["observed_at"] <= c["cutoff_ts"] and b["timeframe"] == "D" for b in bars
        ),
        "window",
    )
    return dict(bars=bars, swings=swings(bars))


def cases():
    doc = json.loads(SUBSET.read_text())
    require(
        doc["source_hash"] == digest(json.loads(BANK.read_text())), "bank hash mismatch"
    )
    result = []
    for c, d in zip(select(), doc["cases"], strict=True):
        require(
            (c["id"], c["symbol"], c["cutoff_ts"], digest(c["window"]), stratum(c))
            == tuple(
                d[k] for k in ("id", "symbol", "cutoff_ts", "window_hash", "stratum")
            ),
            "selection mismatch",
        )
        require(len(set(d["oracle_ids"])) == len(d["oracle_ids"]) == 3, "oracle count")
        result.append(d | {"window": c["window"]})
    return result


def diagnose(group, ret):
    from app.rag.query import build_query_v1

    checks = {}
    for c in group:
        f = extract_features(market(c))
        q1, q2 = build_query_v1(f), build_query(f)

        def ids(q, mode="hybrid_rrf"):
            return [
                h["chunk_id"] for h in ret.search(q, mode, 3, threshold=0.775)["hits"]
            ]

        checks[c["id"]] = dict(
            v1=ids(q1), v2=ids(q2), D=ids(q2, "hybrid_rerank"), q1=q1, q2=q2
        )
        require(
            any(
                ret.meta[k]["category"] in ("counterexample", "confusable")
                for k in c["oracle_ids"]
            ),
            "contrast card",
        )
    return checks


def diversity(checks, key):
    counts = Counter(cid for d in checks.values() for cid in d[key])
    high = max(counts.values())
    return len(counts), high, sorted(k for k in counts if counts[k] == high)


def schedule(group, checks):
    for i, c in enumerate(group):
        row = checks[c["id"]]
        arms = "ABCO"
        j = i % 4
        for arm in arms[j:] + arms[:j] + ("D" if row["D"] != row["v2"] else ""):
            yield c, arm


def setup(db, group, checks, *, rid=RID, cap=CAP):
    seeds = json.loads(PA.read_text())
    require(
        len(seeds) == 3 and digest(seeds) == json.loads(BANK.read_text())["rule_hash"],
        "PA rules changed",
    )
    cfg = dict(
        rule_bundle_version=digest(seeds),
        cases=digest(group),
        checks=checks,
        limits=LIMITS,
        model=MODELS["deepseek"],
        static=STATIC_IDS[:3],
        threshold=0.775,
        rrf_pool=None,
    )
    if db.execute("SELECT count(*) FROM eval_runs").fetchone()[0]:
        saved = json.loads(
            one(db, "SELECT config_json FROM eval_runs WHERE id=?", (rid,))[
                "config_json"
            ]
        )
        saved.pop("frozen_rule_version_ids_json")
        require(dump(saved) == dump(cfg), "experiment settings changed")
        return
    budget.configure(db, 0, cap)
    ids = import_rules(db, [Rule(**x) for x in seeds])
    for rule_id in ids:
        confirm_rule(db, rule_id)
    cfg["frozen_rule_version_ids_json"] = ids
    insert(
        db,
        "eval_runs",
        dict(
            id=rid,
            experiment_type="retrieval",
            split="final",
            status="running",
            config_json=dump(cfg),
            started_at=utc(),
        ),
    )
    db.execute("""CREATE TABLE trials(case_id TEXT, arm TEXT, job_id TEXT UNIQUE REFERENCES review_jobs(id),
              seconds REAL, error TEXT, PRIMARY KEY(case_id,arm))""")
    # Extra guard across all months. Hold the worst 12k + 1800 cost per in-flight call.
    worst = budget.cost(
        MODELS["deepseek"], LIMITS["max_input_tokens"], LIMITS["max_output_tokens"]
    )
    db.execute(f"""CREATE TRIGGER phase3_guard BEFORE INSERT ON llm_calls
    WHEN NEW.ledger_type!='eval' OR NEW.model_provider!='deepseek' OR NEW.model_name!='deepseek-flash'
    OR NEW.eval_run_id IS NOT '{rid}' OR NEW.purpose NOT IN ('review_stage1','repair_retry')
    OR NOT EXISTS(SELECT 1 FROM trials t JOIN review_jobs j ON t.job_id=j.id
      WHERE j.id=NEW.job_id AND j.status='stage1' AND j.strategy_mode='fixed' AND j.run_mode='historical_eval')
    OR (SELECT COUNT(*) FROM llm_calls WHERE job_id=NEW.job_id)>=2
    OR NEW.reserved_micro_usd>{worst}
    OR {worst}+(SELECT coalesce(sum(CASE WHEN status='settled' THEN actual_micro_usd ELSE {worst} END),0)
          FROM llm_calls)>{cap}
    BEGIN SELECT RAISE(ABORT,'phase3 cap or scope'); END""")
    # Later cutoffs are frozen first so an expansion never joins disjoint windows.
    for c in sorted(group, key=lambda x: x["cutoff_ts"], reverse=True):
        snapshot.capture(db, c["symbol"], c["window"])
        snapshot.freeze(db, c["symbol"], mode="historical_eval", cutoff=c["cutoff_ts"])


def create_job(db, c, arm, *, rid=RID):
    mid = one(
        db,
        "SELECT id FROM evidence_manifests WHERE symbol=? AND cutoff_ts=?",
        (c["symbol"], c["cutoff_ts"]),
    )["id"]
    plan = plans.save(
        db,
        NewPlan(
            symbol=c["symbol"],
            original_intent_text="BLIND_ONLY",
            buy_reason="BLIND_ONLY",
            claimed_pattern="unknown",
            entry_conditions_json=[],
            invalidation_conditions_json=[],
        ),
    )["plan"]
    jid = jobs.start(
        db,
        plan["id"],
        plan["current_version_id"],
        mid,
        provider="deepseek",
        strategy="fixed",
        mode="historical_eval",
        eval_run_id=rid,
    )
    insert(db, "trials", dict(case_id=c["id"], arm=arm, job_id=jid))
    return jid


class Guard(ModelAdapter):
    def __init__(self, c, expected, paid):
        super().__init__()
        self.c = c
        self.expected = expected
        self.paid = paid

    def check(self, provider):
        require(provider == "deepseek", "provider")
        if self.paid:
            super().check(provider)

    async def send(self, provider, body):
        require(
            provider == "deepseek"
            and body["model"] == "deepseek-flash"
            and body["max_tokens"] == 1800
            and body["temperature"] == 0,
            "model drift",
        )
        system, user, *follow_up = body["messages"]
        require(
            [m["role"] for m in follow_up] in ([], ["assistant", "user"])
            and all("BLIND_ONLY" not in m["content"] for m in follow_up),
            "unexpected follow-up",
        )
        require("Blind price action analysis" in system["content"], "stage")
        data = json.loads(user["content"])
        require(
            data.keys()
            <= {
                "rules",
                "cutoff_ts",
                "market",
                "history",
                "knowledge_cards",
                "structure_facts",
            }
            and data["cutoff_ts"] == self.c["cutoff_ts"]
            and "BLIND_ONLY" not in user["content"],
            "unexpected input",
        )
        seeds = json.loads(PA.read_text())
        require(
            len(data["rules"]) == 3
            and sorted((r["title"], r["body_text"]) for r in data["rules"])
            == sorted((r["title"], r["body_text"]) for r in seeds),
            "rules",
        )
        bars = data["market"]["recent_bars"]
        require(len(bars) == 60 and not data["market"]["events"], "missing bars")
        for sent, source in zip(bars, self.c["window"], strict=True):
            require(
                sent[0] == self.c["symbol"] + "/D/" + source["trade_date"]
                and sent[2:]
                == [str(source[k + "_price"]) for k in ("open", "high", "low", "close")]
                + [source["volume"], source["bar_status"]],
                "OHLCV mismatch",
            )
        cards = data.get("knowledge_cards", [])
        expected = self.expected
        if follow_up and "structure_facts" in data:
            expected = expected[:len(cards)]
        require([x["chunk_id"] for x in cards] == expected, "card drift or trimming")
        if self.paid:
            return await super().send(provider, body)
        output = dict(
            schema_version="1.0",
            references=[
                dict(
                    ref_id=x["chunk_id"],
                    record_id=x["content_hash"],
                    item_kind="kb_chunk",
                )
                for x in cards
            ],
            trend_context=dict(regime="range", summary="fixture", evidence_refs=[]),
            pattern=dict(
                name="unknown",
                structure_status="unclear",
                components=[],
                key_level_behavior="",
                supporting_reasons=[],
                counter_reasons=[],
                rule_version_ids=[],
                data_gaps=[],
            ),
        )
        return {
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            "choices": [{"message": {"content": dump(output)}}],
        }


async def trial(db, c, arm, check, provider, paid, index_path, *, rid=RID):
    jid = create_job(db, c, arm, rid=rid)
    jobs.transition(db, jid, "stage1")
    job = engine.current(db, jid)
    evidence = snapshot.read(
        db, job["manifest_id"], mode="historical_eval", initial_only=True
    )
    cfg = (
        None
        if arm == "E"
        else RagConfig(
            mode=MODES[arm],
            top_k=3,
            provider=provider,
            index_path=index_path,
            oracle_ids=tuple(c["oracle_ids"]) if arm == "O" else (),
        )
    )
    expected = dict(
        A=[],
        B=list(STATIC_IDS[:3]),
        C=check["v2"],
        E=check["v2"],
        D=check.get("D"),
        O=c.get("oracle_ids"),
    )[arm]
    adapter = Guard(c, expected, paid)
    t = monotonic()
    error = None
    try:
        async with asyncio.timeout(LIMITS["automatic_timeout_seconds"]):
            await engine.stage_call(
                db,
                job,
                "stage1",
                evidence,
                adapter,
                lambda *_: None,
                rag=cfg,
                run_id=rid,
            )
        jobs.transition(db, jid, "partial_stage1_only")
    except Exception as exc:
        error = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        jobs.transition(db, jid, "failed")
        if error != "failed_needs_manual":
            print(c["id"], arm, error, flush=True)
    db.execute(
        "UPDATE trials SET seconds=?,error=? WHERE job_id=?",
        (monotonic() - t, error, jid),
    )
    return error


async def batch(path, group, checks, provider, index_path, paid=False):
    require(not paid or path == DB, "isolated path required")
    require(
        MODELS["deepseek"]["model_name"] == "deepseek-flash"
        and LIMITS["max_repair_retries"] == 1,
        "settings",
    )
    migrate(path)
    with connect(path) as db:
        setup(db, group, checks)
        old = set(db.execute("SELECT case_id,arm FROM trials"))
        tasks = [(c, a) for c, a in schedule(group, checks) if (c["id"], a) not in old]
        if paid:
            require(not old, "existing trial records, refusing a second paid batch")
        for offset in range(0, len(tasks), 4):
            errors = await asyncio.gather(
                *(
                    trial(db, c, a, checks[c["id"]], provider, paid, index_path)
                    for c, a in tasks[offset : offset + 4]
                )
            )
            spent, held = db.execute("""SELECT coalesce(sum(actual_micro_usd),0),
            coalesce(sum(reserved_micro_usd) FILTER(WHERE status!='settled'),0) FROM llm_calls""").fetchone()
            print(
                ("paid " if paid else "offline fixture ")
                + f"{min(offset + 4, len(tasks))}/{len(tasks)} settled={spent} held={held} microUSD",
                flush=True,
            )
            if any(e and e != "failed_needs_manual" for e in errors):
                raise RuntimeError("dispatch stopped, inspect trials")
        require(
            not db.execute(
                "SELECT 1 FROM review_stage_outputs WHERE stage!='stage1'"
            ).fetchone(),
            "stage leak",
        )
        db.execute(
            "UPDATE eval_runs SET status='completed',finished_at=? WHERE id=?",
            (utc(), RID),
        )


def run(paid=False):
    from app.rag.store import INDEX

    group = cases()
    provider = LocalEmbeddingProvider(local_files_only=True)
    with Retriever(provider, INDEX) as ret:
        checks = diagnose(group, ret)
    print(
        diversity(checks, "v1"),
        diversity(checks, "v2"),
        "trials",
        len(list(schedule(group, checks))),
    )
    if paid:
        require(not DB.exists(), "refuse to overwrite or repeat a paid batch")
    with TemporaryDirectory() as tmp:
        asyncio.run(batch(Path(tmp) / "check.sqlite3", group, checks, provider, INDEX))
    if paid:
        DB.parent.mkdir(exist_ok=True)
        if not os.getenv("DEEPSEEK_API_KEY"):
            for line in (ROOT.parent / ".env").read_text().splitlines():
                if line.startswith("DEEPSEEK_API_KEY="):
                    os.environ["DEEPSEEK_API_KEY"] = (
                        line.partition("=")[2].strip().strip("\"'")
                    )
        ModelAdapter().check("deepseek")
        # Exclusive creation prevents two paid processes from sharing a new ledger.
        DB.touch(exist_ok=False)
        asyncio.run(batch(DB, group, checks, provider, INDEX, paid=True))


def frac(n, d):
    return f"{n}/{d}" if d else "N/A (0/0)"


def pattern(out):
    p = out.get("pattern") if isinstance(out, dict) else None
    if isinstance(p, dict) and p.get("name") and p.get("structure_status"):
        return (p["name"], p["structure_status"])


def positive(p):
    return bool(p and p[1] in ("candidate", "formed"))


def hit(r, key="final"):
    p = r[key]
    return positive(p) and p[0] == r["stratum"]


def issue(msg, raw):
    if "exact_neckline" in msg:
        return "exact_neckline"
    if "stale_historical" in msg:
        return "stale"
    if "duplicate" in msg:
        return "duplicate"
    if "chronological" in msg:
        return "chronology"
    if "trend_context" in msg:
        return "trend_context"
    if "kb_chunk" in msg or "PA-" in msg:
        return "kb_chunk"
    if "ref" in msg:
        if isinstance(raw, dict) and any(
            x.get("item_kind") == "kb_chunk" and x.get("ref_id") in msg
            for x in raw.get("references") or []
            if isinstance(x, dict) and isinstance(x.get("ref_id"), str)
        ):
            return "kb_chunk"
        return "other_ref"
    return "price" if "range" in msg else "other"


def collect(db, group, checks, *, arm=None):
    from app.db.records import rows
    from app.rag.store import digest as content_hash

    records = {}
    tasks = ((c, arm) for c in group) if arm else schedule(group, checks)
    for c, a in tasks:
        case = c["id"]
        t = one(db, "SELECT * FROM trials WHERE case_id=? AND arm=?", (case, a))
        key = (t["job_id"],)
        calls = rows(db, "SELECT * FROM llm_calls WHERE job_id=? ORDER BY rowid", key)
        outputs = rows(
            db, "SELECT * FROM review_stage_outputs WHERE job_id=? ORDER BY seq_no", key
        )
        audits = [json.loads(o["sanitized_input_json"]) for o in outputs]
        errors = [
            issue(o["validation_errors_json"], json.loads(o["raw_output_json"]))
            for o in outputs
            if o["validation_errors_json"]
        ]
        raw = json.loads(outputs[0]["raw_output_json"]) if outputs else None
        valid = (
            json.loads(outputs[-1]["validated_output_json"] or "null")
            if outputs
            else None
        )
        cards = (
            json.loads(audits[-1]["messages"][1]["content"]).get("knowledge_cards", [])
            if audits
            else []
        )
        hashes = {x["chunk_id"]: content_hash(x["raw"]) for x in cards}
        refs = [
            x
            for x in (valid or {}).get("references", [])
            if x["item_kind"] == "kb_chunk"
        ]
        records[case, a] = dict(
            case=case,
            stratum=c["stratum"],
            arm=a,
            seconds=t["seconds"],
            error=t["error"],
            first=pattern(raw),
            final=pattern(valid),
            valid=valid,
            raw=raw,
            errors=errors,
            quote=json.loads(outputs[-1]["raw_output_json"]) if valid else raw,
            calls=calls,
            audits=audits,
            first_ok=bool(outputs and outputs[0]["validation_status"] == "passed"),
            retry=any(x["purpose"] == "repair_retry" for x in calls),
            cards=list(hashes),
            cites=[x["ref_id"] for x in refs],
            legal=sum(hashes.get(x["ref_id"]) == x["record_id"] for x in refs),
        )
    return records


def metrics(group):
    from evals.metrics import p95
    import re

    n = len(group)
    good = sum(bool(x["valid"]) for x in group)
    retry = sum(x["retry"] for x in group)
    failures = Counter(e for x in group for e in x["errors"])
    calls = [c for r in group for c in r["calls"]]
    audits = [a for r in group for a in r["audits"]]
    tokens = [
        c["actual_input_tokens"] for c in calls if c["actual_input_tokens"] is not None
    ]
    refs = sum(len(r["cites"]) for r in group)
    spent = sum(x["actual_micro_usd"] or 0 for x in calls)
    held = sum(x["reserved_micro_usd"] for x in calls if x["status"] != "settled")
    kept = sum(a.get("kb_kept", 0) for a in audits)
    trimmed = sum(a.get("kb_trimmed", 0) for a in audits)
    cached = sum(
        int(re.search(r"cached=(\d+)", c["reconciliation_note"])[1])
        for c in calls
        if c["status"] == "settled"
    )
    return dict(
        cache=frac(cached, sum(tokens)),
        first=frac(sum(x["first_ok"] for x in group), n),
        final=frac(good, n),
        retry=frac(retry, n),
        repaired=frac(sum(x["retry"] and bool(x["valid"]) for x in group), retry),
        errors=failures,
        bars=frac(sum(a["kept"] == 60 for a in audits), len(calls)),
        tokens=f"{frac(sum(tokens), len(tokens))} = {sum(tokens) / len(tokens):.1f}"
        if tokens
        else "N/A",
        kept=kept,
        trimmed=trimmed,
        legal=frac(sum(r["legal"] for r in group), refs),
        cited=frac(sum(bool(r["cites"]) for r in group), good),
        calls=len(calls),
        spent=spent,
        held=held,
        p95=p95([r["seconds"] for r in group if r["seconds"] is not None]),
    )


def names(p):
    return "/".join(p) if p else "无输出"


def usd(value):
    return f"${value / 1_000_000:.6f}"


def table(lines, header, body):
    lines.extend(["", "|" + "|".join(header) + "|", "|" + "---|" * len(header)])
    for row in body:
        require(len(row) == len(header), "table shape")
        lines.append(
            "|"
            + "|".join(str(x).replace("|", "／").replace("\n", " ") for x in row)
            + "|"
        )
    lines.append("")


def score(group, key):
    pos = [r for r in group if r["stratum"] != "control"]
    neg = [r for r in group if r["stratum"] == "control"]

    def part(rows, fn):
        valid = [r for r in rows if r[key]]
        return frac(sum(fn(r) for r in valid), len(valid))

    def label(r):
        return r[key][0] == r["stratum"]

    def ok(r):
        return hit(r, key)

    detail = []
    for k in KINDS[:3]:
        subset = [r for r in pos if r["stratum"] == k]
        detail.append(f"{part(subset, label)} · {part(subset, ok)}")
    return [
        part(pos, label),
        part(pos, ok),
        frac(sum(ok(r) for r in pos), len(pos)),
        *detail,
        part(group, lambda r: r[key][0] == "double_bottom"),
        part(neg, lambda r: positive(r[key])),
        sum(not r[key] for r in neg),
    ]


def paired(records, group, left, right):
    pairs = [
        (records[c["id"], left], records[c["id"], right])
        for c in group
        if c["stratum"] != "control"
    ]
    common = [(lhs, r) for lhs, r in pairs if lhs["final"] and r["final"]]
    gains = [lhs["case"] for lhs, r in common if hit(lhs) and not hit(r)]
    losses = [lhs["case"] for lhs, r in common if not hit(lhs) and hit(r)]
    return [
        f"{left} 对 {right}",
        frac(len(common), len(pairs)),
        frac(sum(hit(lhs) for lhs, r in common), len(common)),
        frac(sum(hit(r) for lhs, r in common), len(common)),
        ", ".join(gains) or "无",
        ", ".join(losses) or "无",
    ]


def make_report(db):
    run = one(db, "SELECT * FROM eval_runs WHERE id=?", (RID,))
    cfg = json.loads(run["config_json"])
    group = cases()
    require(
        cfg["cases"] == digest(group) and run["status"] == "completed",
        "batch missing or inputs changed",
    )
    d = cfg["checks"]
    records = collect(db, group, d)
    groups = {a: [r for r in records.values() if r["arm"] == a] for a in MODES}
    summary = {a: metrics(g) for a, g in groups.items() if g}
    total = metrics(list(records.values()))
    require(
        total["calls"] == db.execute("SELECT count(*) FROM llm_calls").fetchone()[0]
        and total["spent"] + total["held"] <= CAP,
        "ledger mismatch",
    )
    diff = [cid for cid, r in d.items() if r["D"] != r["v2"]]
    lines = [
        "# Stage 1 盲审 · 英文知识检索对照实验",
        "",
        f"同批次 {run['started_at']} 至 {run['finished_at']}（UTC）。DeepSeek Flash，固定策略，温度 0。真实调用 {total['calls']} 次，含定向纠错，按峰价上界核销 {usd(total['spent'])}，未结 {usd(total['held'])}，占用上限 $0.350000。",
        "",
        f"任务 {len(records)} 个，首答通过 {total['first']}，最终通过 {total['final']}，纠错成功 {total['repaired']}。每次输入保留 60 根日线 {total['bars']}，有效输出卡片引用合法 {total['legal']}。未用额度 {usd(CAP - total['held'] - total['spent'])}。",
        "",
        "## 离线检索体检",
        "",
        "两版查询共用本地 ONNX、全量 RRF、偏移 60 和前三名。共 60 个位置。最高频按出现题数计。相同 20 个窗口曾用于观察并改进模板，以下是描述性结果，没有独立相关性标注。",
    ]
    diag = []
    for key in ("v1", "v2"):
        count, high, ids = diversity(d, key)
        words = sum(len(x[key.replace("v", "q")].split()) for x in d.values())
        diag.append(
            [
                key,
                f"{words}/20 = {words / 20:.1f}",
                frac(count, 125),
                ", ".join(ids),
                frac(high, 20),
            ]
        )
    table(
        lines,
        ["模板", "平均英文词数", "不同卡片 / 语料", "最高频卡片", "出现题数"],
        diag,
    )
    lines.append(
        f"D 在余弦严格超过 0.775 时才允许替换。实测差异 {len(diff)}/20（{', '.join(diff)}）。只额外派发有差异的题，其他 {20 - len(diff)}/20 直接复用 C。"
    )
    lines.append(
        "多样性上升并不保证相关性。BE 的两个窗口都不再共同召回 SG-005、SG-001，但价格下探与收回仍可能引向不匹配的结构卡。"
    )
    table(
        lines,
        ["题号", "标的", "v1 Top-3", "v2 / C Top-3", "D 不同则列出", "O 独立选卡"],
        [
            [
                c["id"],
                c["symbol"],
                ", ".join(x["v1"]),
                ", ".join(x["v2"]),
                ", ".join(x["D"]) if c["id"] in diff else "复用 C",
                ", ".join(c["oracle_ids"]),
            ]
            for c in group
            for x in [d[c["id"]]]
        ],
    )
    lines.extend(
        [
            "## 实验边界",
            "",
            "A 只用三条 pa.json 原文，B 加固定 DB-004、WG-005、SB-001，C 加 v2 全量 RRF，O 加按匿名截点前价格摘要逐题选定的三张卡，D 为门槛重排。三张卡共用 12,000 输入上限，篇幅有差异。各题轮换四组派发顺序，最多四个并发任务。只调用 Stage 1，成功后以 partial_stage1_only 结束，未请求任何下游阶段。每个任务至多一次定向纠错。",
            "",
            "breakout_cases.json 按股票和结构代理分层，确定性抽取每股两题、每层五题。历史补录不能证明截点时已取得该版本。原题库按后 20 日表现筛选，阳性含先达 +10% 的条件，阴性含跌破且未达 +10% 的条件。阴性仍可能存在合理候选。分类、积极命中与误报均相对该机械定义，不能外推交易收益。",
            "",
            "O 组使用截点前 60 根日线及已确认拐点摘要，由本轮助手逐题选卡并在调用前冻结，未向模型传入抽样层、选卡理由、用户观点或未来价格。卡片标题与内容本身可能引导分类。O 是受限参考组，不能视作专家金标准或理论上限。",
            "",
            "## 校验、预算与知识引用",
            "",
            "通过按任务计，纠错成功分母为实际触发纠错的任务。除标注 D 合并外，D 只计新增任务。错误按每次被拒输出的首个校验错误计，同题可能被拒两次。",
        ]
    )
    table(
        lines,
        ["组", "首答通过", "最终通过", "纠错触发", "纠错成功", "拒绝输出/调用"],
        [
            [
                a,
                m["first"],
                m["final"],
                m["retry"],
                m["repaired"],
                frac(sum(m["errors"].values()), m["calls"]),
            ]
            for a, m in summary.items()
        ],
    )
    errors = [
        "duplicate",
        "chronology",
        "trend_context",
        "kb_chunk",
        "other_ref",
        "price",
        "other",
    ]
    table(
        lines,
        ["组", *errors],
        [
            [a, *[frac(m["errors"][k], m["calls"]) for k in errors]]
            for a, m in summary.items()
        ],
    )
    lines.append(
        "K 线与 Token 按调用计，包含纠错。知识卡保留与裁剪按所有请求的卡片次数汇总。合法率逐条核对有效输出 references 中的卡片 ID 和当次正文哈希。引用率按有至少一条正式卡片引用的有效输出计。零引用的合法率无定义。"
    )
    table(
        lines,
        [
            "组",
            "完整60根",
            "平均输入 Token",
            "kb_kept",
            "kb_trimmed",
            "合法引用",
            "引用率",
        ],
        [
            [a, m["bars"], m["tokens"], m["kept"], m["trimmed"], m["legal"], m["cited"]]
            for a, m in summary.items()
        ],
    )
    lines.extend(
        [
            "## 形态表现",
            "",
            "首答读原始可解析的名称与状态，即使其他字段未通过。有效列取最终通过校验的结果。类型只比名称，积极命中还要求 candidate 或 formed。分形态列依次为类型命中与积极命中。双底占比包括阴性，误报为阴性中任意积极判断。缺失单列，不能当作正确拒绝。D 合并使用对应 C 的结果，无独立性。",
        ]
    )
    groups["D合并"] = [
        records.get((c["id"], "D"), records[c["id"], "C"]) for c in group
    ]
    table(
        lines,
        [
            "组",
            "输出",
            "阳性类型",
            "阳性积极",
            "积极/全部阳性",
            "双底",
            "三推",
            "支撑",
            "双底占比",
            "阴性误报",
            "阴性缺失",
        ],
        [
            [a, label, *score(g, key)]
            for a, g in groups.items()
            if g
            for key, label in [("first", "首答"), ("final", "有效")]
        ],
    )
    lines.append(
        "以下只比较双方均有有效结果的同一道阳性题。新增与丢失均以左组相对右组计。"
    )
    table(
        lines,
        ["对照", "共同阳性", "左积极", "右积极", "新增", "丢失"],
        [paired(records, group, lhs, r) for lhs, r in ("BA", "CB", "OC", "CA")],
    )
    lines.extend(
        [
            "## 费用与延迟",
            "",
            "按每次真实 usage 与配置峰价上界向上取整，区分缓存命中。金额是本地保守核销，未经供应商账单核对。P95 使用最近秩，计入检索、工具、校验与纠错。D 仅列新增开销。",
        ]
    )
    table(
        lines,
        [
            "组",
            "调用",
            "缓存命中/输入 Token",
            "已核销",
            "未结预留",
            "总占用",
            "任务 P95 秒",
        ],
        [
            [
                a,
                m["calls"],
                m["cache"],
                usd(m["spent"]),
                usd(m["held"]),
                usd(m["spent"] + m["held"]),
                f"{m['p95']:.3f}",
            ]
            for a, m in [*summary.items(), ("总计", total)]
        ],
    )
    lines.append(
        "缓存比例明显不同，尤其是 A。实际成本同时受到缓存、纠错和输出长度影响，不能把费用差全归于知识卡。"
    )
    audit = audit_necklines(group, records)
    ok = sum(row[-1] == "符合" for row in audit)
    n = sum(row[-1] != "组件不全" for row in audit)
    lines.extend(
        [
            "",
            "## 引用忠实度复算",
            "",
            f"对所有正式引用 PA-DB-004 的有效输出，按该卡 Criteria 检查所选两低严格之间的最高价及其日期。{n}/{len(audit)} 具备三组件，其中 {frac(ok, n)} 同时符合。按未取整原价比较，表格保留两位小数。此项为事后诊断，只覆盖这一条规则，不计入原校验。",
        ]
    )
    table(lines, ["题", "组", "两低日期", "模型颈线", "区间最高", "判断"], audit)
    matched = (
        digest([[key, v["raw"], v["valid"]] for key, v in records.items()])
        == REVIEW_DIGEST
    )
    lines.extend(
        [
            "## 结果解读",
            "",
            *(interpretation() if matched else ["新批次尚需重新抽样核查。"]),
            "",
            "## 配对原话与引用抽查",
            "",
            "以下为完成后目的抽样，由助手逐条对照知识卡和行情核查，未由独立专家复标。引文逐字摘自通过校验的原始响应，失败时取首答并标注。b0 至 b59 为按时间排列的行情别名。正式引用列出 ID，未引用无法判断是否使用。",
        ]
    )
    for cid, note in REVIEW.items() if matched else []:
        c = next(x for x in group if x["id"] == cid)
        lines.extend([f"### {cid} · {c['symbol']} · {c['cutoff_ts'][:10]}", ""])
        for a in "ABCO":
            r = records[cid, a]
            out = r["quote"]
            p = out["pattern"]
            quote = p["key_level_behavior"]
            lines.extend(
                [
                    f"{a} · {names(pattern(out))} · "
                    + ("有效" if r["valid"] else "首答未通过")
                    + " · "
                    + (", ".join(r["cites"]) or "无有效卡片引用"),
                    "",
                    f"“{quote}”",
                    "",
                ]
            )
        lines.extend([note, ""])
    lines.extend(
        [
            "## 逐题原始明细",
            "",
            "B、C、O 与 D 的选卡见上表。逐次输入、原始模型输出、校验错误和核销记录保存在独立 SQLite 中。",
        ]
    )
    table(
        lines,
        [
            "题号",
            "层",
            "组",
            "首答",
            "最终",
            "错误",
            "有效引用",
            "调用",
            "秒",
            "已核销",
            "未结",
        ],
        [
            [
                case,
                r["stratum"],
                a,
                names(r["first"]),
                names(r["final"]),
                ", ".join(r["errors"]) or r["error"] or "—",
                ", ".join(r["cites"]) or "—",
                len(r["calls"]),
                f"{r['seconds']:.3f}",
                usd(sum(c["actual_micro_usd"] or 0 for c in r["calls"])),
                usd(
                    sum(
                        c["reserved_micro_usd"]
                        for c in r["calls"]
                        if c["status"] != "settled"
                    )
                ),
            ]
            for (case, a), r in records.items()
        ],
    )
    lines.extend(
        [
            "## 冻结信息",
            "",
            f"子集与输入摘要 {cfg['cases']}",
            "",
            f"规则摘要 {cfg['rule_bundle_version']}",
        ]
    )
    example = next(
        x["rag"] for r in records.values() for x in r["audits"] if "rag" in x
    )
    lines.extend(
        [
            "",
            f"语料 {example['corpus_version']}",
            "",
            f"嵌入 {example['embedding_model_version']}",
            "",
            f"特征 {example['feature_version']} · 检索器 {example['retriever_version']} · 本地知识检索无付费调用。",
        ]
    )
    return lines


# Tie qualitative comments to the sampled outputs, so a new batch cannot inherit them.
REVIEW_DIGEST = "9d9490c34fad95b8f1b2e12ec92e78e60e6a2add936eb28d140e1fa39094911e"
REVIEW = {
    "B08": "B 的首答虽列 DB-004，却把 8 月 26 日高点放进 8 月 18 至 21 日之间。C 也用了区间外的 27 日。两者纠错后仍被拒，区间内最高实际为 19 日 489.30。O 引 SB-001 与 CP-003，明确区分接近与守稳，符合两卡的区分原则，但没给出完整支撑带，也未命中双底标签。A 同样关注更早支撑，未给出积极结论。",
    "B12": "A 与 O 的局部两低之间实际最高为 6 月 16 日 249.51。B 引 DB-004 却取次日 245.91，日期顺序正确仍不满足卡片的最大值要求。O 引 CP-001，但没有像卡片要求的那样完整列举两种分段。C 列出 233.59、249.51、232.24、242.42、225.55 五个转折，命中三推且指出末段跌幅扩大。C 未正式引卡，不能把命中归因于使用了某一张卡。",
    "B13": "A、B、C 均用 4 月 7 日与 21 日为两端。B 引 DB-004、C 引 DB-002，均要求取区间最高价，但模型都取了 9 日 159.55，漏掉 14 日的 161.72。O 引 CP-007，并在反证中承认 17 日与 21 日之间缺乏独立反弹。这两根在窗口中相邻，O 虽命中三推类型，分段依据不足。",
    "B29": "阴性对照。A 缺失顶层 trend_context。B 首答列 DB-004 却把 3 月 20 日高点 26.53 放在 2 月 25 日与 3 月 4 日之间。C 引同卡，3 月 3 日 25.31 确为两端间最高，局部用卡正确，仍给出积极候选。O 换成 3 月 4 日与 26 日两端，但漏掉了此时在区间内的 26.53。局部引用忠实与阴性误报可以同时发生。",
    "B36": "A、B、O 都依赖 3 月的低点。B 引 DB-004 且 75.06 是区间最高，但引用正确不能确保旧锚点能解释 6 月行情。C 引 CE-020，该卡要求评估收盘跌破前低的幅度与次数。6 月 10 日收 105.05 仍高于 9 日低点 101.20，模型强调的是两日间没有反弹，未展示该卡的核心检验。O 收到了旧拐点反例，仍对过往结构给出积极候选。",
    "B32": "A 和 O 聚焦 7 月，忽略 9 月回测。B 引 DB-004，253.31 是所选两端间最高，但末日收盘 266.65 已在其上，须区分单日收上与后续跟随。C 提到了最新 251.30，却没有讨论距离较近的 249.05。O 已有 SB-017 和 CP-003，仍未分析该次回测，也没有正式引卡。四组均未积极命中支撑位。",
}


def audit_necklines(group, records, arms=MODES):
    checks = []
    for c in group:
        highs = {b["trade_date"]: b["high_price"] for b in c["window"]}
        for a in arms:
            r = records.get((c["id"], a))
            if not r or "PA-DB-004" not in r["cites"]:
                continue
            anchors = {x["label"]: x for x in r["valid"]["pattern"]["components"]}
            labels = ("first_low", "neckline_high", "second_low")
            if not all(k in anchors for k in labels):
                checks.append([c["id"], a, "—", "—", "—", "组件不全"])
                continue
            start, day, end = [anchors[k]["bar_ref"].split("/")[-1] for k in labels]
            values = {k: v for k, v in highs.items() if start < k < end}
            maximum = max(values.values(), default=None)
            price = float(anchors["neckline_high"]["price"])
            ok = maximum is not None and values.get(day) == maximum == price
            checks.append(
                [
                    c["id"],
                    a,
                    f"{start} 至 {end}",
                    f"{day} · {price:.2f}",
                    f"{max(values, key=values.get)} · {maximum:.2f}"
                    if values
                    else "无中间交易日",
                    "符合" if ok else "不符",
                ]
            )
    return checks


def interpretation():
    return [
        "B 对 A。首答积极命中从 3/15 到 4/15，但最终按全部阳性计均为 2/15，共同有效 10 题中各中 2 题。B 最终通过从 17/20 降到 13/20，新增文本未显示稳定收益。",
        "",
        "C 对 B。共同有效阳性 10 题中，C 新增 B02、B12，丢失 B21，净增一题。首答双底占比从 17/20 降到 8/20。C 的有效阴性误报为 3/4，B 为 2/3，两个分母不同。两组共同有效的三道阴性均误报 B16 和 B23。D 的三道替换题中，两题保留相同名称与状态。B19 的首答从积极变为非积极，两组最终均因引用错误被拒，不能计作有效避险。",
        "",
        "O 对 C。在 13 道共同有效阳性中多中两题，但首答阴性误报由 4/5 升至 5/5。O 的卡也可能诱导某种解释。仅凭本批无法区分更强的召回、标签暗示与随机波动。",
        "",
        "自动检索有改善空间。更直接的限制是模型能否选择合适的时间区间，按卡片计算并保持引用对齐。B33 四个主组均把第二底（3 月 11 日）之后的 3 月 12 日高点错标为颈线，纠错无效。B19 四组及 D 均引用错版 K 线，例如 A 用 b26 指代 11 月 26 日，实际应为 b27。检索无法独自解决这些问题。",
        "",
        "建议生产仍默认 off。C 可保留为实验配置，先用程序确定两低之间的最高价，校验转折与引用版本，再用新窗口验证。20 题只覆盖 10 只股票，每题每组仅一次独立首答，纠错不算重复实验，不能据此断定某种策略优胜或改善交易结果。",
    ]


def write_report():
    import sqlite3
    from contextlib import closing
    from evals.breakout_eval import as_html

    with closing(sqlite3.connect(DB.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        lines = make_report(db)
    OUT.with_suffix(".md").write_text("\n".join(lines) + "\n")
    OUT.with_suffix(".html").write_text(
        as_html(lines).replace("PA 形态识别 · 专项评测", "Stage 1 知识检索消融")
    )
    print(OUT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_mutually_exclusive_group()
    command.add_argument(
        "--report",
        action="store_true",
        help="render the existing batch without model calls",
    )
    command.add_argument(
        "--paid",
        action="store_true",
        help="one isolated batch of DeepSeek Flash Stage 1 calls, $0.35 cap",
    )
    args = parser.parse_args()
    if not args.report:
        run(args.paid)
    if args.report or args.paid:
        write_report()


if __name__ == "__main__":
    main()
