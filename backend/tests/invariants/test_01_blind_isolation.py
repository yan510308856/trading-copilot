import asyncio

import pytest
from app.db.records import dump, rows, utc
from app.db.repositories import jobs, plans, profiles
from app.domain.risk import NewPlan
from app.harness import engine
from app.retrieval.importer import Review, import_reviews


def test_canary(db, plan_data, bar, blind, comparison, fake):
    secret = "CANARY_X7"
    plan = plans.save(db, NewPlan(**(plan_data | {"buy_reason": secret})))["plan"]
    sources = import_reviews(
        db,
        [
            Review(
                symbol="AAPL",
                pattern_type="double_bottom",
                trade_occurred_at=utc(),
                authored_at=utc(),
                body_text=secret,
                source_system="import_csv",
                source_record_id=str(i),
                deviation_tags_json=["early"],
                deviation_confirmed_at=utc(),
            )
            for i in range(3)
        ],
    )
    pid = profiles.draft(
        db,
        pattern_type="double_bottom",
        deviation_type="early",
        summary_text=secret,
        source_ids=[s["id"] for s in sources],
    )
    profiles.decide(db, pid, "confirm")
    jid = jobs.prepare_live(db, plan["id"], lambda *_: ([bar()], []))
    adapter = fake(blind, comparison)
    final = asyncio.run(engine.run(db, jid, adapter))
    assert final["status"] == "completed", final["failure_reason"]
    assert len(adapter.calls) == 2 and secret in dump(adapter.calls[1])
    stage1 = (
        dump(adapter.calls[0])
        + dump(rows(db, "SELECT * FROM tool_invocations WHERE stage='stage1'"))
        + dump(rows(db, "SELECT * FROM review_stage_outputs WHERE stage='stage1'"))
    )
    assert all(
        s not in stage1 for s in [secret, "retrieve_rules", "retrieve_cases", "request_user_clarification"]
    )
    assert pid not in dump(adapter.calls)
    assert pid in dump(rows(db, "SELECT * FROM review_stage_outputs WHERE stage='stage2b'"))


@pytest.mark.parametrize("name", ["retrieve_rules", "retrieve_cases", "request_user_clarification"])
def test_denied(db, plan, manifest, fake, name):
    jid = jobs.start(db, plan["id"], plan["current_version_id"], manifest["id"], strategy="agent")
    adapter = fake(dict(action_type="call_tool", tool_name=name, gap_reason="injection"))
    result = asyncio.run(engine.run(db, jid, adapter))
    assert name not in dump(adapter.calls)
    assert result["status"] == "failed" and result["failure_reason"] == "rejected_permission"
    assert db.execute("SELECT status,allowed_check_passed FROM tool_invocations").fetchone() == (
        "rejected_permission",
        0,
    )
