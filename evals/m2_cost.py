"""M2 独立历史模拟。先 --freeze，默认只读，--live 每个模型每题仅可派发一次。"""

import argparse
import asyncio
import json
import os
from datetime import datetime
from time import monotonic

from app import config
from app.db.connection import connect, immediate, migrate
from app.db.records import digest, dump, insert, one, utc
from app.db.repositories import executions, jobs, plans
from app.domain.risk import NewPlan
from app.harness import budget, engine, validator
from app.harness.llm_adapter import ModelAdapter
from app.market import provider, snapshot
from app.retrieval.importer import Rule, confirm_rule, import_rules

DATA = config.ROOT / "data"
DB = DATA / "m2.sqlite3"
CASES = [
    ("AAPL", "2026-12-09", "double_bottom", "359.50", "340.56", "pending"),
    ("MSFT", "2026-12-14", "three_push_wedge", "477.83", "446.13", "invalidated"),
    ("AMZN", "2026-12-14", "support_buy", "252.33", "249.19", "confirmed"),
    ("GOOG", "2026-12-14", "double_bottom", "298.15", "259.08", "pending"),
    ("SPY", "2026-12-11", "support_buy", "695.45", "686.75", "confirmed"),
]
RULES = {
    "general": "日线结构须有高低点依据。区分候选与确认，未定稿的收盘价不能用于确认。",
    "double_bottom": "辨认两个相近低点及中间反弹高点，区分候选双底与收盘突破颈线。",
    "three_push_wedge": "检查三段下推是否各有反弹分隔，关注下跌动能和逆势风险。",
    "support_buy": "核对既有支撑的回测、企稳及跌破反证，触及支撑并不等于确认。",
}


def source(symbol, interval):
    path = DATA / f"m2-{symbol}-{interval}.json"
    if not path.exists():
        path.write_text(dump(provider.chart(symbol, interval)))
    return json.loads(path.read_text())


def freeze():
    if DB.exists():
        raise ValueError("已存在冻结库，拒绝覆盖")
    inputs = [source(c[0], "1d") for c in CASES]
    intraday = source("AAPL", "5m")
    migrate(DB)
    with connect(DB) as db:
        ids = import_rules(
            db,
            [
                Rule(
                    rule_key=k,
                    pattern_type=k,
                    title=k,
                    body_text=v,
                    is_shared_stage1=k == "general",
                    source_system="m2_simulation",
                    source_record_id=k,
                )
                for k, v in RULES.items()
            ],
        )
        for rid in ids:
            confirm_rule(db, rid)
        for (symbol, day, pattern, entry, stop, category), data in zip(CASES, inputs):
            bars = [b for b in provider.daily(data, 500, datetime.now(provider.NY)) if b["trade_date"] <= day]
            if symbol == "AAPL":
                noon = datetime.fromisoformat(day + "T12:00:00-05:00")
                ticks = [q for t, q in provider.quotes(intraday) if t.date() == noon.date() and t < noon]
                if len(ticks) != 30:
                    raise ValueError("盘中切片不完整")
                bars = [b for b in bars if b["trade_date"] < day] + [
                    provider.aggregate(ticks)
                    | provider.SOURCE
                    | dict(
                        trade_date=day,
                        timeframe="D",
                        observed_at=utc(noon),
                        bar_status="forming",
                        source_version="v8-5m",
                    )
                ]
            bars = bars[-250:]
            if len(bars) != 250 or bars[-1]["trade_date"] != day:
                raise ValueError("行情不完整")
            snapshot.capture(db, symbol, bars + provider.weekly(bars))
            m = snapshot.freeze(db, symbol, mode="historical_eval", cutoff=bars[-1]["observed_at"])

            def condition(cid, op, price):
                return dict(
                    id=cid,
                    text=f"日线收盘 {op} {price}",
                    requires_close=True,
                    threshold_price=price,
                    operator=op,
                    bar_ref=f"{symbol}/D/{day}",
                )

            plan = NewPlan(
                symbol=symbol,
                original_intent_text=f"收盘突破 {entry} 才考虑入场，跌破 {stop} 放弃。",
                buy_reason="核对候选结构与收盘条件",
                claimed_pattern=pattern,
                planned_shares=10,
                planned_entry_price=entry,
                stop_loss_price=stop,
                entry_conditions_json=[condition("entry", ">", entry)],
                invalidation_conditions_json=[condition("invalid", "<", stop)],
                exit_conditions_json=[condition("exit", "<", stop)],
            )
            plans.save(db, plan)
            insert(
                db,
                "eval_cases",
                dict(
                    id=symbol,
                    split="dev",
                    segment_group_id=symbol + "-" + day,
                    symbol=symbol,
                    cutoff_ts=m["cutoff_ts"],
                    manifest_id=m["id"],
                    complexity="simple" if pattern == "support_buy" else "complex",
                    case_category=category,
                    user_plan_json=dump(plan.model_dump(mode="json")),
                    ground_truth_pattern_json="{}",
                    ground_truth_signal_json=dump({"category": category}),
                    created_at=utc(),
                ),
            )
            print(symbol, m["cutoff_ts"], bars[-1]["bar_status"], digest(bars))


def recover_blind(db, previous, jid):
    """仅复用冻结的响应，保留旧终态及其轮数、纠错和工具消耗。"""
    old = engine.current(db, previous)
    new = engine.current(db, jid)
    if (
        old["status"] != "failed"
        or old["failure_reason"] != "failed_needs_manual"
        or any(
            old[k] != new[k]
            for k in (
                "manifest_id",
                "plan_version_id",
                "model_name",
                "frozen_rule_version_ids_json",
                "cutoff_ts",
            )
        )
    ):
        raise ValueError("冻结输入或模型不同")
    rec = one(
        db, "SELECT * FROM review_stage_outputs WHERE job_id=? ORDER BY rowid DESC LIMIT 1", (previous,)
    )
    if rec["stage"] != "stage1" or "references: invalid version b" not in rec["validation_errors_json"]:
        raise ValueError("只允许恢复短编号解码错误")
    evidence = snapshot.read(db, new["manifest_id"], mode="historical_eval")
    audit = json.loads(rec["sanitized_input_json"])
    raw = json.loads(rec["raw_output_json"])
    if digest(audit) != rec["prompt_digest"]:
        raise ValueError("原请求摘要不匹配")
    rules = engine.job_rules(db, jid, shared=True)
    output = validator.validate("stage1", engine.resolve(raw, audit["record_map"], evidence), evidence, rules)
    jobs.transition(db, jid, "stage1")
    with immediate(db):
        db.execute(
            """UPDATE review_jobs SET turns_used=?,repair_retries_used=?,tool_calls_used=? WHERE id=?""",
            (old["turns_used"], old["repair_retries_used"], old["tool_calls_used"], jid),
        )
    if not jobs.publish(
        db, jid, "stage1", output, inputs=audit, raw_output=raw, validation="repaired_passed"
    ):
        raise ValueError("归档盲审校验未通过")


async def measure(symbol, provider_name, adapter, ledger, *, missing=False):
    run_id = f"m2-{symbol}-{provider_name}"
    with connect(DB) as db:
        previous = None
        if missing:
            previous = json.loads(
                one(db, "SELECT summary_metrics_json FROM eval_runs WHERE id=?", (run_id,))[
                    "summary_metrics_json"
                ]
            )
            if (
                previous["status"] != "failed"
                or previous["held"]
                or previous["reason"] != "failed_needs_manual"
            ):
                return
            run_id += "-continuation"
        case = one(db, "SELECT * FROM eval_cases WHERE id=?", (symbol,))
        plan = one(db, "SELECT * FROM plans WHERE symbol=?", (symbol,))
        if db.execute("SELECT 1 FROM eval_runs WHERE id=?", (run_id,)).fetchone():
            return
        config_data = dict(
            frozen_rule_version_ids_json=[
                r[0] for r in db.execute("SELECT id FROM rule_versions ORDER BY id")
            ],
            rule_bundle_version=digest(RULES),
            model=config.MODELS[provider_name]["model_name"],
            strategy="fixed",
            stage2_mode="split",
            repeat_k=1,
        )
        insert(
            db,
            "eval_runs",
            dict(
                id=run_id,
                experiment_type="model",
                split="dev",
                config_json=dump(config_data),
                status="running",
                started_at=utc(),
            ),
        )
        start = monotonic()
        jid = jobs.start(
            db,
            plan["id"],
            plan["current_version_id"],
            case["manifest_id"],
            mode="historical_eval",
            eval_run_id=run_id,
            provider=provider_name,
        )
        if previous:
            recover_blind(db, previous["job_id"], jid)
        final = await engine.run(db, jid, adapter, case_id=symbol, ledger=ledger, run_id=run_id)
        elapsed = round((monotonic() - start) * 1000)
        usage = one(
            ledger,
            """SELECT count(*) calls,sum(actual_input_tokens) input,sum(actual_output_tokens) output,
            sum(actual_micro_usd) micro_usd,sum(CASE WHEN status!='settled' THEN reserved_micro_usd ELSE 0 END) held
            FROM llm_calls WHERE eval_run_id=?""",
            (run_id,),
        )
        metrics = usage | dict(
            job_id=jid,
            case=symbol,
            provider=provider_name,
            latency_ms=elapsed,
            status=final["status"],
            reason=final["failure_reason"],
            repairs=final["repair_retries_used"],
            clarification_count=final["clarification_count"],
        )
        if previous:
            metrics["original_job_id"] = previous["job_id"]
            for key in ("input", "output", "calls", "latency_ms", "micro_usd"):
                metrics[key] += previous[key]
        with immediate(db):
            db.execute(
                "UPDATE eval_runs SET status=?,summary_metrics_json=?,finished_at=? WHERE id=?",
                ("completed" if final["status"] == "completed" else "failed", dump(metrics), utc(), run_id),
            )
        if symbol == "AAPL" and final["status"] == "completed":
            executions.save(
                db,
                executions.Execution(
                    viewed_review_job_id=jid,
                    decision_type="abandoned",
                    decision_reason="模拟登记，盘中未到收盘，不执行交易",
                    decision_at=case["cutoff_ts"],
                    reminder_influence="not_applicable",
                ),
                plan_id=plan["id"],
            )
        print(dump(metrics), flush=True)
        return metrics


async def live(missing=False):
    if not DB.exists():
        raise ValueError("请先冻结题目")
    env = config.ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            key, _, value = line.partition("=")
            if key in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
                os.environ.setdefault(key, value.strip().strip("\"'"))
    adapter = ModelAdapter()
    for name in config.MODELS:
        adapter.check(name)
    migrate(config.DB_PATH)
    with connect(config.DB_PATH) as ledger:
        print(budget.balance(ledger)["eval"], flush=True)

        async def series(name):
            for symbol, *_ in CASES:
                result = await measure(symbol, name, adapter, ledger, missing=missing)
                if result and (result["held"] or result["reason"] == "分类或总预算不足"):
                    break

        await asyncio.gather(*(series(name) for name in config.MODELS))
        print(budget.balance(ledger)["eval"])


def report():
    if not DB.exists():
        raise ValueError("尚无冻结库")
    with connect(DB) as db:
        for name in config.MODELS:
            result = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT summary_metrics_json FROM eval_runs WHERE summary_metrics_json IS NOT NULL ORDER BY id"
                )
                if json.loads(r[0])["provider"] == name
            ]
            result = list({x["case"]: x for x in result}.values())
            for row in result:
                print(dump(row))
            if result:
                print(
                    name,
                    len(result),
                    {
                        k: sum(x[k] or 0 for x in result) / len(result)
                        for k in ("input", "output", "micro_usd", "latency_ms")
                    },
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--freeze", action="store_true")
    group.add_argument("--live", action="store_true")
    group.add_argument("--continue-missing", action="store_true")
    args = parser.parse_args()
    if args.freeze:
        freeze()
    elif args.live or args.continue_missing:
        asyncio.run(live(args.continue_missing))
    else:
        report()
