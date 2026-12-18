import json

from app.config import LIMITS
from app.db.connection import immediate
from app.db.records import dump, insert, one, rows, uid, utc


def _event(db, pid, status, note=None):
    stamp = utc()
    insert(
        db,
        "profile_status_events",
        dict(
            id=uid("event"),
            profile_version_id=pid,
            status=status,
            effective_at=stamp,
            first_seen_at=stamp,
            note=note,
        ),
    )


def draft(
    db, *, pattern_type, deviation_type, summary_text, source_ids, previous_id=None, created_by_call_id=None
):
    with immediate(db):
        stamp = utc()
        sources = rows(
            db,
            """SELECT * FROM review_versions WHERE id IN (SELECT value FROM json_each(?))
            AND time_verified=1 AND deviation_confirmed_at IS NOT NULL AND deviation_confirmed_at<=?
            AND trade_occurred_at<=? AND authored_at<=? AND first_seen_at<=?""",
            (dump(source_ids), stamp, stamp, stamp, stamp),
        )
        if not sources or len({s["logical_review_id"] for s in sources}) != len(source_ids):
            raise ValueError("来源缺失、未确认或逻辑交易重复")
        if len(sources) < LIMITS["profile_min_occurrences"]:
            raise ValueError("独立复盘数量未达到画像触发门槛")
        for s in sources:
            if deviation_type not in json.loads(s["deviation_tags_json"]) or pattern_type not in (
                "general",
                s["pattern_type"],
            ):
                raise ValueError("来源偏差或形态不匹配")
        logical = (
            one(db, "SELECT logical_profile_id FROM profile_versions WHERE id=?", (previous_id,))[
                "logical_profile_id"
            ]
            if previous_id
            else uid("habit")
        )
        number = db.execute(
            "SELECT coalesce(max(version_no),0)+1 FROM profile_versions WHERE logical_profile_id=?",
            (logical,),
        ).fetchone()[0]
        times = [s["trade_occurred_at"] for s in sources]
        pid = uid("profile")
        insert(
            db,
            "profile_versions",
            dict(
                id=pid,
                logical_profile_id=logical,
                version_no=number,
                pattern_type=pattern_type,
                deviation_type=deviation_type,
                occurrence_count=len(sources),
                window_start=min(times),
                window_end=max(times),
                summary_text=summary_text,
                created_by_call_id=created_by_call_id,
                created_at=stamp,
            ),
        )
        db.executemany(
            "INSERT INTO profile_sources VALUES (?,?,?)",
            [(pid, s["logical_review_id"], s["id"]) for s in sources],
        )
        _event(db, pid, "draft")
        return pid


LATEST = """SELECT p.*, (SELECT status FROM profile_status_events e WHERE e.profile_version_id=p.id
              ORDER BY effective_at DESC,rowid DESC LIMIT 1) AS status FROM profile_versions p"""


def decide(db, pid, action, note=None):
    with immediate(db):
        target = one(db, LATEST + " WHERE p.id=?", (pid,))
        transitions = {
            ("draft", "confirm"): "active",
            ("draft", "reject"): "rejected",
            ("active", "revoke"): "revoked",
        }
        status = transitions.get((target["status"], action))
        if not status:
            raise ValueError("非法画像状态迁移")
        if status == "active":
            versions = rows(db, LATEST + " WHERE p.logical_profile_id=?", (target["logical_profile_id"],))
            for version in versions:
                if version["version_no"] > target["version_no"] and version["status"] in (
                    "active",
                    "revoked",
                    "superseded",
                ):
                    raise ValueError("不能覆盖已确认的新版画像")
                if version["status"] == "active":
                    _event(db, version["id"], "superseded")
        _event(db, pid, status, note)
        return status
