from datetime import datetime
from typing import Literal

from pydantic import Field

from app.db.connection import immediate
from app.db.records import digest, dump, insert, one, rows, uid, utc
from app.domain.risk import Pattern, StrictModel


class Rule(StrictModel):
    rule_key: str = Field(min_length=1)
    pattern_type: Literal["general", "three_push_wedge", "double_bottom", "support_buy"]
    timeframe: str = "D"
    title: str
    body_text: str
    is_shared_stage1: bool = False
    status: Literal["draft"] = "draft"
    source_system: str = Field(min_length=1)
    source_record_id: str = Field(min_length=1)
    time_verified: bool = True


class Review(StrictModel):
    symbol: str
    pattern_type: Pattern
    timeframe: str = "D"
    trade_occurred_at: datetime | None = None
    authored_at: datetime | None = None
    deviation_tags_json: list[str] = Field(default_factory=list)
    deviation_confirmed_at: datetime | None = None
    structural_features_json: dict = Field(default_factory=dict)
    body_text: str
    source_system: Literal["import_markdown", "import_csv"]
    source_record_id: str = Field(min_length=1)
    time_verified: bool = True
    eval_segment_group_id: str | None = None


def import_rules(db, items):
    ids = []
    with immediate(db):
        for rule in items:
            data = rule.model_dump()
            previous = rows(
                db,
                """SELECT * FROM rule_versions WHERE source_system=:source_system
                AND source_record_id=:source_record_id ORDER BY version_no DESC LIMIT 1""",
                data,
            )
            fingerprint = digest(data)
            if previous:
                if previous[0]["rule_key"] != rule.rule_key:
                    raise ValueError("同一来源不能更换规则标识")
                if previous[0]["content_hash"] == fingerprint:
                    ids.append(previous[0]["id"])
                    continue
            number = db.execute(
                "SELECT coalesce(max(version_no),0)+1 FROM rule_versions WHERE rule_key=?", (rule.rule_key,)
            ).fetchone()[0]
            rid = uid("rule")
            insert(
                db,
                "rule_versions",
                data | dict(id=rid, version_no=number, first_seen_at=utc(), content_hash=fingerprint),
            )
            db.execute("INSERT INTO rule_versions_fts VALUES (?,?,?)", (rid, rule.title, rule.body_text))
            ids.append(rid)
    return ids


def confirm_rule(db, rid):
    with immediate(db):
        rule = one(db, "SELECT * FROM rule_versions WHERE id=?", (rid,))
        if rule["status"] != "draft" or not rule["time_verified"]:
            raise ValueError("只能确认已核实的草稿")
        if db.execute(
            """SELECT 1 FROM rule_versions WHERE rule_key=:rule_key AND version_no>:version_no
                         AND confirmed_at IS NOT NULL""",
            rule,
        ).fetchone():
            raise ValueError("不能回退规则版本")
        stamp = utc()
        db.execute(
            """UPDATE rule_versions SET status='superseded',superseded_at=?
                      WHERE rule_key=? AND status='active'""",
            (stamp, rule["rule_key"]),
        )
        db.execute("UPDATE rule_versions SET status='active',confirmed_at=? WHERE id=?", (stamp, rid))
        return one(db, "SELECT * FROM rule_versions WHERE id=?", (rid,))


def append_review(db, data, stamp):
    previous = rows(
        db,
        """SELECT * FROM review_versions WHERE source_system=:source_system
        AND source_record_id=:source_record_id ORDER BY version_no DESC LIMIT 1""",
        data,
    )
    last = previous[0] if previous else None
    # 内部执行重复发布时，服务器生成的确认和写作时间不构成内容变更。
    content = data.copy()
    if data["source_system"] == "app":
        content.pop("authored_at")
        content.pop("deviation_confirmed_at")
    fingerprint = digest(content)
    if last and last["content_hash"] == fingerprint:
        return last
    data = data | dict(
        id=uid("review"),
        content_hash=fingerprint,
        imported_at=stamp,
        first_seen_at=stamp,
        logical_review_id=last["logical_review_id"] if last else uid("logical"),
        version_no=last["version_no"] + 1 if last else 1,
    )
    insert(db, "review_versions", data)
    return one(db, "SELECT * FROM review_versions WHERE id=?", (data["id"],))


def import_reviews(db, items):
    results = []
    with immediate(db):
        for item in items:
            if not item.authored_at or not item.trade_occurred_at:
                # 两个时间列均 NOT NULL，返回待核实原文，绝不伪造时间。
                results.append(item.model_dump(mode="json") | {"time_verified": False, "id": None})
                continue
            data = item.model_dump()
            for key in ("trade_occurred_at", "authored_at", "deviation_confirmed_at"):
                if data[key] is not None:
                    data[key] = utc(data[key])
            for key in ("deviation_tags_json", "structural_features_json"):
                data[key] = dump(data[key])
            results.append(append_review(db, data, utc()))
    return results
