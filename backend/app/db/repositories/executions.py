from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field

from app.db.connection import immediate
from app.db.records import dump, insert, one, uid, utc
from app.domain.risk import StrictModel
from app.retrieval.importer import append_review


class ExecutionPatch(StrictModel):
    decision_at: datetime | None = None
    order_submitted_at: datetime | None = None
    filled_at: datetime | None = None
    actual_avg_price: Decimal | None = Field(default=None, gt=0)
    actual_shares: int | None = Field(default=None, gt=0, strict=True)
    post_trade_notes: str | None = None
    next_time_action: str | None = None
    user_confirmed_deviations_json: list[str] = Field(default_factory=list)
    agent_advice_followed: bool | None = None


class Execution(ExecutionPatch):
    plan_version_id: str | None = None
    viewed_review_job_id: str | None = None
    decision_type: Literal[
        "ordered_as_planned", "ordered_deviated_after_review", "ordered_bypassed_review", "abandoned"
    ]
    decision_reason: str
    reminder_influence: Literal[
        "waited", "modified_plan", "abandoned_due_to_reminder", "no_effect", "not_applicable"
    ]


def save(db, item, *, plan_id=None, execution_id=None):
    with immediate(db):
        stamp = utc()
        data = item.model_dump(mode="json", exclude_unset=execution_id is not None)
        for k in ("decision_at", "order_submitted_at", "filled_at"):
            if data.get(k):
                data[k] = utc(data[k])
        if "user_confirmed_deviations_json" in data:
            data["user_confirmed_deviations_json"] = dump(data["user_confirmed_deviations_json"])
            data["deviations_confirmed_at"] = stamp if item.user_confirmed_deviations_json else None
        if execution_id:
            old = one(db, "SELECT * FROM execution_records WHERE id=?", (execution_id,))
            plan_id, vid = old["plan_id"], old["plan_version_id"]
        else:
            vid = (
                item.plan_version_id
                or one(db, "SELECT current_version_id FROM plans WHERE id=?", (plan_id,))[
                    "current_version_id"
                ]
            )
            if item.viewed_review_job_id:
                one(
                    db,
                    "SELECT id FROM review_jobs WHERE id=? AND plan_id=? AND plan_version_id=?",
                    (item.viewed_review_job_id, plan_id, vid),
                )
            data.update(plan_id=plan_id, plan_version_id=vid, created_at=stamp, id=uid("execution"))
        planned = one(db, "SELECT planned_shares FROM plan_versions WHERE id=? AND plan_id=?", (vid, plan_id))
        if "actual_shares" in data:
            n = planned["planned_shares"]
            data["shares_delta"] = item.actual_shares - n if item.actual_shares and n is not None else None
        data["updated_at"] = stamp
        if execution_id:
            fields = ", ".join(f"{k}=:{k}" for k in data)
            db.execute(f"UPDATE execution_records SET {fields} WHERE id=:id", data | {"id": execution_id})
        else:
            insert(db, "execution_records", data)
            execution_id = data["id"]
        return one(db, "SELECT * FROM execution_records WHERE id=?", (execution_id,))


def publish(db, eid):
    with immediate(db):
        e = one(
            db,
            """SELECT e.*, p.symbol, v.claimed_pattern FROM execution_records e
            JOIN plans p ON p.id=e.plan_id JOIN plan_versions v ON v.id=e.plan_version_id WHERE e.id=?""",
            (eid,),
        )
        trade = (
            e["decision_at"]
            if e["decision_type"] == "abandoned"
            else e["order_submitted_at"] or e["filled_at"]
        )
        if not trade:
            raise ValueError("请先补齐实际交易或放弃决定时间再发布")
        stamp = utc()
        data = dict(
            source_system="app",
            source_execution_id=eid,
            source_record_id=eid,
            symbol=e["symbol"],
            pattern_type=e["claimed_pattern"] or "unknown",
            trade_occurred_at=trade,
            authored_at=stamp,
            deviation_confirmed_at=stamp,
            deviation_tags_json=e["user_confirmed_deviations_json"],
            structural_features_json="{}",
            body_text="\n".join(
                filter(None, [e["decision_reason"], e["post_trade_notes"], e["next_time_action"]])
            ),
        )
        review = append_review(db, data, stamp)
        db.execute(
            """UPDATE execution_records SET logical_review_id=?,deviations_confirmed_at=?,updated_at=?
                      WHERE id=?""",
            (review["logical_review_id"], review["deviation_confirmed_at"], stamp, eid),
        )
        return review
