import sqlite3
from time import monotonic
from typing import Literal

from pydantic import Field, ValidationError

from app import telemetry
from app.config import LIMITS
from app.db.connection import immediate
from app.db.records import dump, insert, uid, utc
from app.domain.risk import Pattern, StrictModel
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


class ToolArgs(StrictModel):
    gap_reason: str = Field(min_length=1, description="What is missing and why this lookup is needed")


class ExpandArgs(ToolArgs):
    target_bars: int = Field(default=LIMITS["max_daily_bars"], ge=1, le=LIMITS["max_daily_bars"])


class WeeklyArgs(ToolArgs):
    timeframe: Literal["W"] = "W"


class RuleArgs(ToolArgs):
    pattern_type: Pattern | None = None


class QuestionArgs(ToolArgs):
    question: str = Field(min_length=1)


PARAMETERS = {
    "expand_lookback_window": (ExpandArgs, "Extend the daily window up to the frozen cutoff."),
    "fetch_higher_timeframe": (WeeklyArgs, "Check weekly bars at the same cutoff."),
    "check_event_risk": (ToolArgs, "Check known events for unusual price or volume changes."),
    "retrieve_rules": (RuleArgs, "Look up frozen rules for the pattern under review."),
    "retrieve_cases": (ToolArgs, "Read matching cases and discipline reminders."),
    ASK: (
        QuestionArgs,
        "Propose one question. Include it in clarification_question with the full analysis.",
    ),
}


def schemas(stage):
    definitions = []
    for name in sorted(ALLOW[stage]):
        model, description = PARAMETERS[name]
        function = {
            "name": name,
            "description": description,
            "parameters": model.model_json_schema(),
        }
        definitions.append({"type": "function", "function": function})
    return definitions


def native_result(name, result):
    """The refreshed user message already contains the compacted source records."""
    if name == ASK:
        return {"status": "proposed", "clarification_question": result}
    if name == "retrieve_cases":
        return {"status": result["retrieval_status"], "source": "discipline"}
    summary = {"status": "ok" if result else "empty", "count": len(result)}
    if name == "retrieve_rules":
        return summary | {"source": "rules", "rule_ids": [r["id"] for r in result]}
    if name == "check_event_risk":
        return summary | {"source": "market.events"}
    if result:
        summary.update(first_bar_ref=result[0]["bar_ref"], last_bar_ref=result[-1]["bar_ref"])
    return summary | {"source": "market"}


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
                **{
                    k: p[k] for k in ("deviation_type", "occurrence_count", "window_start", "window_end")
                },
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
    db,
    job,
    stage,
    name,
    args,
    gap,
    evidence,
    emit,
    *,
    pattern=None,
    case_id=None,
    eval_memory_fixture=None,
    tool_call_id=None,
):
    start = monotonic()
    jid = job["id"]
    allowed = name in ALLOW[stage] and (stage != "stage2_combined" or job["ledger_type"] == "eval")
    status = "rejected_permission"
    refs = []
    # Parse model arguments only after permission and atomic quota checks. Even
    # malformed JSON must reach the audit block without exposing it in logs.
    if tool_call_id is not None:
        encoded, args = args, {}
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
        model, _ = PARAMETERS[name]
        try:
            if tool_call_id is not None:
                if not isinstance(encoded, str):
                    raise ValueError("工具参数必须是 JSON 字符串")
                parsed = model.model_validate_json(encoded, strict=True)
            else:
                parsed = model.model_validate(args | {"gap_reason": gap}, strict=True)
        except ValidationError as exc:
            raise ValueError("工具参数不合法") from exc
        gap = parsed.gap_reason
        args = parsed.model_dump(exclude={"gap_reason"}, exclude_none=True, exclude_unset=True)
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
            if (
                tool_call_id is not None
                and db.execute(
                    "SELECT 1 FROM tool_invocations WHERE job_id=? AND tool_name=? AND status='ok'",
                    (jid, ASK),
                ).fetchone()
            ):
                raise ValueError("仅允许一次澄清")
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
        summary = {"count": len(refs)}
        if tool_call_id is not None:
            summary["tool_call_id"] = tool_call_id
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
                result_summary_json=dump(summary),
                impact_note="仅供当前阶段核对" if status == "ok" else status,
                created_at=utc(),
            ),
        )
        telemetry.record(
            "tool",
            stage=stage,
            tool=name if allowed else "denied",
            status=status,
            tool_ms=event["latency_ms"],
        )
        emit("tool_call", event)
