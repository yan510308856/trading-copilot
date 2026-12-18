import sqlite3
from time import monotonic

from app.config import LIMITS
from app.db.connection import immediate
from app.db.records import dump, insert, uid, utc
from app.domain.schemas import Stage2BOutput
from app.domain.swings import swings
from app.market import snapshot
from app.retrieval import hybrid

MARKET = {"expand_lookback_window", "fetch_higher_timeframe", "check_event_risk"}
ASK = "request_user_clarification"
ALLOW = {
    "stage1": MARKET,
    "stage2a": MARKET | {"retrieve_rules", ASK},
    "stage2a_clarified": MARKET | {"retrieve_rules"},
    "stage2b": {"retrieve_cases"},
    "stage2_combined": MARKET | {"retrieve_rules", "retrieve_cases", ASK},
}


def market(db, job, evidence, name, args):
    mid = job["manifest_id"]
    target = args.get("target_bars", LIMITS["max_daily_bars"])
    if name == "expand_lookback_window" and (
        type(target) is not int or not 1 <= target <= LIMITS["max_daily_bars"]
    ):
        raise ValueError("窗口超限")
    if job["run_mode"] != "replay":
        snapshot.expand(db, mid, name, target)
    pool = snapshot.read(db, mid, mode=job["run_mode"])
    if name == "check_event_risk":
        evidence["events"] = pool["events"]
        return pool["events"]
    frame = "W" if name == "fetch_higher_timeframe" else "D"
    extra = [b for b in pool["bars"] if b["timeframe"] == frame][-target:]
    merged = {b["bar_ref"]: b for b in evidence["bars"] + extra}
    evidence["bars"] = [merged[k] for k in sorted(merged)]
    if frame == "D":
        evidence["expanded_swings"] = swings([b for b in evidence["bars"] if b["timeframe"] == "D"])
    return extra


def discipline(db, job, pattern, evidence, case_id, eval_memory_fixture=None):
    points = evidence.get("expanded_swings", evidence["swings"])
    features = {"swing_sequence": [p["kind"] for p in points[-4:]]}
    if points:
        features["retracement_pct"] = points[-1]["change_pct"]
    result = hybrid.retrieve_for_job(
        db,
        job["id"],
        pattern,
        eval_case_id=case_id,
        features=features,
        eval_memory_fixture=eval_memory_fixture,
    )
    cases = [
        dict(
            review_version_id=c["id"],
            **{k: c[k] for k in ("symbol", "pattern_type", "similarity_score", "match_reasons")},
        )
        for c in result["cases"]
    ]
    reminders = []
    for p in result["profiles"]:
        reminders.append(
            dict(
                profile_version_id=p["id"],
                source_review_refs=p["sources"],
                template_text=f"{p['window_start'][:10]} 至 {p['window_end'][:10]} 有 {p['occurrence_count']} 次 {p['deviation_type']}，请核对当前条件。",
                **{k: p[k] for k in ("deviation_type", "occurrence_count", "window_start", "window_end")},
            )
        )
    return Stage2BOutput(
        schema_version="1.0",
        retrieval_status="ok" if cases or reminders else "empty",
        reminders=reminders,
        similar_cases=cases,
        error_message=None,
    ).model_dump()


def invoke(
    db, job, stage, name, args, gap, evidence, emit, *, pattern=None, case_id=None, eval_memory_fixture=None
):
    start = monotonic()
    jid = job["id"]
    allowed = name in ALLOW[stage] and (stage != "stage2_combined" or job["ledger_type"] == "eval")
    status = "rejected_permission"
    refs = []
    try:
        if not allowed:
            raise PermissionError(status)
        status = "rejected_limit"
        with immediate(db):
            if not db.execute(
                """UPDATE review_jobs SET tool_calls_used=tool_calls_used+1,updated_at=?
                WHERE id=? AND status=? AND tool_calls_used<?""",
                (utc(), jid, "stage1" if stage == "stage1" else "stage2", LIMITS["max_tool_calls"]),
            ).rowcount:
                raise ValueError(status)
        status = "error"
        if not gap.strip():
            raise ValueError("缺少工具调用理由")
        if name in MARKET:
            result = market(db, job, evidence, name, args)
            refs = [b["id"] for b in result]
        elif name == "retrieve_rules":
            result = hybrid.job_rules(db, jid, pattern=args.get("pattern_type", pattern))
            refs = [r["id"] for r in result]
        elif name == "retrieve_cases":
            try:
                result = discipline(db, job, pattern, evidence, case_id, eval_memory_fixture)
            except (sqlite3.Error, LookupError, ValueError, KeyError):
                result = Stage2BOutput(
                    schema_version="1.0",
                    retrieval_status="error",
                    error_message="历史案例/提醒查询失败",
                    reminders=[],
                    similar_cases=[],
                ).model_dump()
            refs = [p["profile_version_id"] for p in result["reminders"]] + [
                c["review_version_id"] for c in result["similar_cases"]
            ]
        else:
            result = args["question"]
            if not result.strip():
                raise ValueError("澄清问题为空")
        status = result["retrieval_status"] if name == "retrieve_cases" else "ok" if result else "empty"
        return result
    finally:
        event = dict(
            stage=stage,
            tool_name=name,
            status=status,
            gap_reason=gap,
            latency_ms=int((monotonic() - start) * 1000),
        )
        insert(
            db,
            "tool_invocations",
            event
            | dict(
                id=uid("tool"),
                job_id=jid,
                allowed_check_passed=int(allowed),
                args_json=dump(args),
                result_refs_json=dump(refs),
                result_summary_json=dump({"count": len(refs)}),
                impact_note="仅供当前阶段核对" if status == "ok" else status,
                created_at=utc(),
            ),
        )
        emit("tool_call", event)
