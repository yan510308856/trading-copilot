import asyncio
import json

import pytest
from app.api.routes.reviews import Answer
from app.db.records import dump, one
from app.db.repositories import jobs
from app.harness import budget, engine
from app.services import clarifications


@pytest.fixture
def waiting(db, queued, blind, comparison, fake):
    adapter = fake(blind, comparison | {"clarification_question": "是否等收盘？"})
    job = asyncio.run(engine.run(db, queued, adapter))
    assert job["status"] == "awaiting_clarification", job["failure_reason"]
    assert budget.balance(db)["daily"]["reserved_micro_usd"] == 0
    assert job["turns_used"] == 2
    cid = one(db, "SELECT id FROM review_clarifications")["id"]
    return job, Answer(clarification_id=cid, answer_text="LATER_ANSWER", modifies_plan=False)


def test_expires(db, waiting):
    job, body = waiting
    db.execute("UPDATE review_clarifications SET expires_at='2000-01-01T00:00:00Z'")
    with pytest.raises(ValueError):
        clarifications.answer(db, job["id"], body)
    assert engine.current(db, job["id"])["status"] == "expired"
    assert one(db, "SELECT status FROM review_clarifications")["status"] == "expired"


def test_resume_and_replay(db, waiting, fake, comparison, blind):
    job, body = waiting
    jid = job["id"]
    clarifications.answer(db, jid, body)
    with pytest.raises(ValueError):
        clarifications.answer(db, jid, body)
    adapter = fake(comparison)
    final = asyncio.run(engine.run(db, jid, adapter))
    assert final["status"] == "completed" and final["turns_used"] == 3
    assert body.answer_text in dump(adapter.calls)
    original = one(db, "SELECT * FROM review_stage_outputs WHERE stage='stage2a'")
    assert body.answer_text not in dump(original)
    assert (
        one(db, "SELECT clarification_answered_at FROM review_stage_outputs WHERE stage='stage2a_clarified'")[
            "clarification_answered_at"
        ]
        > job["cutoff_ts"]
    )
    replay = jobs.start(
        db, job["plan_id"], job["plan_version_id"], job["manifest_id"], mode="replay", original_job_id=jid
    )
    replay_adapter = fake(blind, comparison)
    asyncio.run(engine.run(db, replay, replay_adapter))
    assert len(replay_adapter.calls) == 2 and body.answer_text not in dump(replay_adapter.calls)


def test_modifies_plan(db, waiting, plan_data, bar):
    from app.domain.risk import PlanVersion

    job, body = waiting
    body.modifies_plan = True
    body.plan_version = PlanVersion(**{k: v for k, v in plan_data.items() if k != "symbol"})
    body.plan_version.buy_reason = "已修改"

    def unavailable(*args):
        assert not db.in_transaction
        raise TimeoutError

    with pytest.raises(TimeoutError):
        clarifications.answer(db, job["id"], body, unavailable)
    assert engine.current(db, job["id"])["status"] == "awaiting_clarification"
    new = clarifications.answer(db, job["id"], body, lambda *_: ([bar()], []))
    assert engine.current(db, new)["status"] == "queued"
    assert engine.current(db, new)["manifest_id"] != job["manifest_id"]
    assert engine.current(db, job["id"])["status"] == "expired"
    assert one(db, "SELECT current_version_id FROM plans")["current_version_id"] != job["plan_version_id"]


@pytest.mark.parametrize(
    "action",
    [
        dict(action_type="ask_user", question="等收盘？"),
        dict(
            action_type="call_tool",
            tool_name="request_user_clarification",
            tool_args={"question": "等收盘？"},
        ),
    ],
)
def test_standalone_question_requires_analysis(db, plan, manifest, blind, comparison, fake, action):
    jid = jobs.start(db, plan["id"], plan["current_version_id"], manifest["id"], strategy="agent")
    adapter = fake(blind, action, comparison | dict(clarification_question="等收盘？"))
    result = asyncio.run(engine.run(db, jid, adapter))
    assert result["status"] == "awaiting_clarification" and result["repair_retries_used"] == 1
    assert "Stage2AOutput" in dump(adapter.calls[-1])
    saved = json.loads(
        one(
            db,
            "SELECT validated_output_json FROM review_stage_outputs WHERE stage='stage2a' AND validated_output_json IS NOT NULL",
        )["validated_output_json"]
    )
    assert saved["clarification_question"] == "等收盘？"
    assert "close_price=11" in saved["conditions"][0]["program_fact_check"]
    assert db.execute("SELECT count(*) FROM review_clarifications").fetchone() == (1,)
    assert budget.balance(db)["daily"]["reserved_micro_usd"] == 0


def test_eval_unanswered_preserves_analysis_and_fixture_sources(
    db, tmp_path, plan, bar, blind, comparison, fake
):
    from app.db.connection import connect, migrate
    from app.db.records import insert, utc
    from app.db.repositories import profiles
    from app.market import snapshot
    from app.retrieval.importer import Review, import_reviews

    path = tmp_path / "memory.sqlite"
    migrate(path)
    with connect(path) as memory:
        sources = import_reviews(
            memory,
            [
                Review(
                    symbol="MSFT",
                    pattern_type="double_bottom",
                    trade_occurred_at="2024-01-04T19:00:00Z",
                    authored_at=utc(),
                    deviation_confirmed_at=utc(),
                    deviation_tags_json=["early"],
                    body_text="独立模拟复盘",
                    source_system="import_csv",
                    source_record_id=str(i),
                )
                for i in range(3)
            ],
        )
        pid = profiles.draft(
            memory,
            pattern_type="double_bottom",
            deviation_type="early",
            summary_text="模拟",
            source_ids=[s["id"] for s in sources],
        )
        profiles.decide(memory, pid, "confirm")
        snapshot.capture(db, "AAPL", [bar()])
        manifest = snapshot.freeze(db, "AAPL", mode="historical_eval", cutoff=utc())
        insert(
            db,
            "eval_cases",
            dict(
                id="case",
                split="dev",
                segment_group_id="one",
                symbol="AAPL",
                manifest_id=manifest["id"],
                cutoff_ts=manifest["cutoff_ts"],
                complexity="simple",
                case_category="pending",
                user_plan_json="{}",
                ground_truth_pattern_json="{}",
                ground_truth_signal_json="{}",
                created_at=utc(),
            ),
        )
        insert(
            db,
            "eval_runs",
            dict(
                id="run",
                experiment_type="model",
                split="dev",
                status="running",
                started_at=utc(),
                config_json=dump(dict(rule_bundle_version="test", frozen_rule_version_ids_json=[])),
            ),
        )
        jid = jobs.start(
            db,
            plan["id"],
            plan["current_version_id"],
            manifest["id"],
            mode="historical_eval",
            eval_run_id="run",
        )
        insert(
            db,
            "eval_run_items",
            dict(
                id="item",
                eval_case_id="case",
                eval_run_id="run",
                variant_label="fixed",
                review_job_id=jid,
                outcome_bucket="scored",
                created_at=utc(),
            ),
        )
        adapter = fake(blind, comparison | dict(clarification_question="等收盘？"))
        result = asyncio.run(engine.run(db, jid, adapter, case_id="case", eval_memory_fixture=memory))
    assert result["status"] == "completed" and result["clarification_count"] == 1 and len(adapter.calls) == 2
    assert db.execute("SELECT clarification_count FROM eval_run_items").fetchone() == (1,)
    assert db.execute(
        "SELECT impact_note FROM tool_invocations WHERE tool_name='request_user_clarification'"
    ).fetchone() == ("用户未回答",)
    assert db.execute("SELECT count(*) FROM review_clarifications").fetchone() == (0,)
    stages = {
        s: json.loads(v)
        for s, v in db.execute("SELECT stage,validated_output_json FROM review_stage_outputs")
    }
    assert stages["stage2a"]["clarification_question"] == "等收盘？" and "stage2a_clarified" not in stages
    assert stages["stage2b"]["retrieval_status"] == "ok"
    refs = stages["stage2b"]["reminders"][0]["source_review_refs"]
    assert {r["review_version_id"] for r in refs} == {s["id"] for s in sources}
    assert all(r["symbol"] == "MSFT" and r["trade_date"] == "2024-01-04" for r in refs)
    assert db.execute("SELECT count(*) FROM review_versions").fetchone() == (0,)
