"""Offline seed. Only initialize an empty database or reopen our completed demo."""

import json
import re
from ast import literal_eval
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from app import config
from app.db.connection import connect, immediate, migrate
from app.db.records import dump, insert, utc
from app.db.repositories import executions, jobs, plans, profiles
from app.domain.risk import Account, NewPlan
from app.harness import tools, validator
from app.market import snapshot
from app.retrieval import hybrid, importer
from app.services.evaluations import archived_items


def report_row(path):
    """Keep the original summary, including its denominators and recorded spend."""
    text = path.read_text(encoding="utf-8")
    title, meta, _ = text.split("\n", 2)
    experiment, split, rid = title.removeprefix("# ").split(" · ")
    period, status, coverage, cost, remaining = meta.split(" · ")
    start, end = period.split(" — ")
    count, planned = map(int, coverage.removeprefix("覆盖 ").split("/"))
    cfg = json.loads(text.split("~~~json\n", 1)[1].split("\n~~~", 1)[0])
    if rid != path.stem or not path.with_suffix(".html").is_file() or len(archived_items(path)) != count:
        raise ValueError(f"报告不完整 {path.name}")
    groups = {}
    for group, key, raw in re.findall(
        r"^\|([^|]+)\|([^|]+)\|([^|]+)\|$", text.split("## 指标\n")[1].split("## 典型")[0], re.M
    )[2:]:
        value = literal_eval(raw) if key == "buckets" or re.fullmatch(r"-?\d+(?:\.\d+)?", raw) else raw
        groups.setdefault(group, {})[key] = value

    def micros(field):
        return int(Decimal(field.split("$")[1]) * 1_000_000)

    summary = dict(
        paired=groups.pop("配对", {}),
        groups=groups,
        completed_items=count,
        planned=planned,
        cost_micro_usd=micros(cost),
        remaining_micro_usd=micros(remaining),
    )
    return dict(
        id=rid,
        experiment_type=experiment,
        split=split,
        started_at=start,
        finished_at=end,
        status=status,
        config_json=dump(cfg | {"offline_archive": True}),
        summary_metrics_json=dump(summary),
        report_md_path=path.name,
        report_html_path=rid + ".html",
    )


def memory(db):
    seed = json.loads((config.ROOT / "config/rules_seed/pa.json").read_text())
    for rid in importer.import_rules(db, [importer.Rule(**rule) for rule in seed]):
        importer.confirm_rule(db, rid)
    now = datetime.now(UTC)
    reviews = []
    for i, symbol in enumerate(["MSFT", "NVDA", "GOOGL"], 1):
        at = now - timedelta(days=7 * i)
        reviews.append(
            importer.Review(
                symbol=symbol,
                pattern_type="double_bottom",
                source_system="import_csv",
                source_record_id=f"demo-{symbol}",
                trade_occurred_at=at,
                authored_at=at + timedelta(hours=2),
                deviation_confirmed_at=at + timedelta(hours=3),
                deviation_tags_json=["提前入场"],
                body_text=f"【演示】{symbol} 盘中越过颈线即买入，未等日线收盘。",
            )
        )
    sources = importer.import_reviews(db, reviews)
    pid = profiles.draft(
        db,
        pattern_type="double_bottom",
        deviation_type="提前入场",
        source_ids=[x["id"] for x in sources],
        summary_text="【演示】双底交易先核对收盘，再检查买入上限。",
    )
    profiles.decide(db, pid, "confirm")


def plan(db, symbol, pattern, intent, entry, stop, shares):
    return plans.save(
        db,
        NewPlan(
            symbol=symbol,
            claimed_pattern=pattern,
            original_intent_text="【离线演示】" + intent,
            buy_reason=intent,
            planned_entry_price=entry,
            max_entry_price=str(Decimal(entry) + 1),
            stop_loss_price=stop,
            planned_shares=shares,
            entry_conditions_json=[
                dict(
                    id="entry",
                    text=f"日线收盘高于 {entry}",
                    requires_close=True,
                    operator=">",
                    threshold_price=entry,
                )
            ],
            invalidation_conditions_json=[
                dict(
                    id="invalid",
                    text=f"日线收盘低于 {stop}",
                    requires_close=True,
                    operator="<",
                    threshold_price=stop,
                )
            ],
            exit_conditions_json=[
                dict(
                    id="exit",
                    text="收盘跌破止损位退出",
                    requires_close=True,
                    operator="<",
                    threshold_price=stop,
                )
            ],
        ),
    )["plan"]


def publish_aapl(db, p):
    bars = json.loads((config.ROOT / "evals/datasets/AAPL.json").read_text())["bars"]
    window = [b for b in bars if b["trade_date"] <= "2026-02-24"][-60:]
    jid = jobs.prepare_live(db, p["id"], lambda *_: (window, []))
    db.execute("UPDATE review_jobs SET model_name=? WHERE id=?", ("离线演示 · 预置分析", jid))
    jobs.transition(db, jid, "stage1")
    job = plans.detail(db, p["id"])["reviews"][0]
    evidence = snapshot.read(db, job["manifest_id"])
    daily = {b["trade_date"]: b for b in evidence["bars"]}
    first, neck, second, last = [daily["2026-02-" + d] for d in ("13", "18", "20", "24")]
    rules = hybrid.job_rules(db, jid, shared=True)
    ids = [r["id"] for r in rules if r["pattern_type"] == "double_bottom"]
    refs = [
        dict(item_kind="bar", ref_id=b["bar_ref"], record_id=b["id"]) for b in (first, neck, second, last)
    ]
    blind = dict(
        schema_version="1.0",
        references=refs,
        trend_context=dict(
            regime="range",
            summary="【离线样例】急跌后两次测试支撑，第二个低点抬高。",
            evidence_refs=[first["bar_ref"], second["bar_ref"]],
        ),
        pattern=dict(
            name="double_bottom",
            structure_status="formed",
            rule_version_ids=ids,
            components=[
                dict(label=label, bar_ref=b["bar_ref"], price=str(b[field]))
                for label, b, field in [
                    ("first_low", first, "low_price"),
                    ("neckline_high", neck, "high_price"),
                    ("second_low", second, "low_price"),
                    ("breakout_or_reversal_bar", last, "close_price"),
                ]
            ],
            key_level_behavior="2 月 24 日收盘突破颈线。",
            supporting_reasons=[
                dict(
                    text="最终收盘站上两低点之间的反弹高点。",
                    evidence_refs=[neck["bar_ref"], last["bar_ref"]],
                )
            ],
            counter_reasons=[dict(text="突破后还没有回踩确认。", evidence_refs=[last["bar_ref"]])],
            data_gaps=[],
        ),
    )

    def save(stage, output, **kwargs):
        valid = validator.validate(stage, output, evidence, rules, **kwargs)
        if not jobs.publish(
            db, jid, stage, valid, inputs={"offline_demo": True, "manifest_id": job["manifest_id"]}
        ):
            raise ValueError(f"演示发布失败 {stage}")
        return valid

    blind = save("stage1", blind)

    def invoke(stage, name, why):
        return tools.invoke(db, job, stage, name, {}, why, evidence, lambda *_: None, pattern="double_bottom")

    invoke("stage2a", "retrieve_rules", "核对双底颈线与收盘条件")
    version = plans.detail(db, p["id"])["versions"][0]
    specs = [c for k in ("entry", "invalidation", "exit") for c in version[k + "_conditions_json"]]
    checks = []
    for spec in specs:
        status, fact = validator.price_fact(spec, last)
        checks.append(
            dict(
                condition_id=spec["id"],
                description=spec["text"],
                status=status,
                explanation="按最后一根日线的最终收盘价核对。",
                program_fact_check=fact,
                evidence_refs=[last["bar_ref"], neck["bar_ref"]],
                rule_version_ids=ids,
            )
        )
    save(
        "stage2a",
        dict(
            schema_version="1.0",
            references=refs,
            conditions=checks,
            clarification_question=None,
            pattern_verdict=dict(
                final_pattern_name="double_bottom",
                final_structure_status="formed",
                unchanged_from_stage1=True,
                objective_delta_reason=None,
                new_evidence_or_rule_refs=[],
            ),
            advice=[
                dict(
                    text="收盘已超过买入上限，等待回落后重新核对。",
                    is_plan_requirement=False,
                    evidence_refs=[last["bar_ref"]],
                )
            ],
        ),
        conditions=specs,
        blind=blind,
        blind_refs=validator.index(evidence, rules),
    )
    save("stage2b", invoke("stage2b", "retrieve_cases", "检查近三次提前入场的复盘来源"))
    return jid


def seed_demo(path=None):
    path = Path(path or config.DB_PATH)
    migrate(path)
    with connect(path) as db:
        if db.execute(
            "SELECT 1 FROM eval_runs WHERE json_extract(config_json,'$.offline_archive')=1"
        ).fetchone():
            return "演示库已初始化，保留现有数据"
        for table in (
            "plans",
            "account_settings",
            "rule_versions",
            "review_versions",
            "profile_versions",
            "market_bars",
            "eval_runs",
            "llm_calls",
        ):
            if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                raise ValueError("仅支持空库，请用 COPILOT_DB_PATH 指定独立演示库")
        reports = [report_row(p) for p in sorted((config.ROOT / "evals/reports").glob("m4_*.md"))]
        if not reports:
            raise ValueError("缺少 M4 冻结报告")
        plans.update_account(db, Account(account_equity=50000, default_max_risk_pct=1))
        memory(db)
        plan(db, "NVDA", "three_push_wedge", "观察第三次下推后的反转，核对仓位风险。", "175", "164", 100)
        skipped = plan(db, "TSLA", "support_buy", "等待前低附近企稳。", "320", "309", 20)
        executions.save(
            db,
            executions.Execution(
                decision_type="abandoned",
                decision_at=utc(),
                decision_reason="【演示】跳空越过买价上限，主动放弃。",
                reminder_influence="not_applicable",
            ),
            plan_id=skipped["id"],
        )
        p = plan(db, "AAPL", "double_bottom", "收盘越过颈线，回踩时最多买 20 股。", "267", "255", 20)
        jid = publish_aapl(db, p)
        at = utc()
        e = executions.save(
            db,
            executions.Execution(
                decision_type="ordered_deviated_after_review",
                viewed_review_job_id=jid,
                decision_at=at,
                order_submitted_at=at,
                filled_at=at,
                actual_avg_price="272.14",
                actual_shares=30,
                decision_reason="【演示】担心错过突破，超价并多买 10 股。",
                reminder_influence="no_effect",
                user_confirmed_deviations_json=["超计划仓位", "追价"],
                next_time_action="下单前核对限价与股数。",
            ),
            plan_id=p["id"],
        )
        executions.publish(db, e["id"])
        with immediate(db):
            for report in reports:
                insert(db, "eval_runs", report)
        return f"已写入 3 条计划、{len(reports)} 份运行记录，模型调用 0 次"


if __name__ == "__main__":
    print(seed_demo())
