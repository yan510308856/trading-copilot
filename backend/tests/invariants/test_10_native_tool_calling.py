"""Provider envelopes are simulated. SQLite, limits, validation and publication are real."""

import json
from copy import deepcopy

import httpx
import pytest

from app import config, telemetry
from app.db.records import dump, one, rows
from app.db.repositories import jobs
from app.domain.schemas import SCHEMAS
from app.harness import engine, tools
from app.harness.compactor import count_tokens
from app.main import app
from app.rag.stage1 import RagConfig

pytestmark = pytest.mark.anyio


def call(name="check_event_risk", cid="evt", **params):
    return dict(
        id=cid,
        type="function",
        function=dict(name=name, arguments=dump({"gap_reason": "核实缺失证据", **params})),
    )


@pytest.fixture
def native(db, plan, manifest):
    return jobs.start(
        db, plan["id"], plan["current_version_id"], manifest["id"], strategy="native_agent"
    )


@pytest.fixture
def scripted(fake):
    """Lists represent provider tool_calls. Objects are content, even if they resemble tool calls."""

    def make(*script):
        adapter = fake(*script)
        send = adapter.send

        async def respond(*args):
            result = await send(*args)
            msg = result["choices"][0]["message"]
            content = json.loads(msg["content"])
            if isinstance(content, list):
                msg.update(role="assistant", tool_calls=content, content=None)
            return result

        adapter.send = respond
        return adapter

    return make


async def test_single_and_parallel_rounds(db, native, scripted, blind, comparison, caplog):
    first = [call("expand_lookback_window", "window", target_bars=120)]
    pair = [call(), call("fetch_higher_timeframe", "week", timeframe="W")]
    rules = [call("retrieve_rules", "rules", pattern_type="double_bottom")]
    adapter = scripted(first, pair, blind, rules, comparison)
    with telemetry.bind(trace_id="native-test"):
        job = await engine.run(db, native, adapter)
    assert job["is_published"] and job["turns_used"] == job["tool_calls_used"] == 5
    assert len(adapter.calls) == 5
    for i, request in enumerate(adapter.calls):
        stage = "stage1" if i < 3 else "stage2a"
        assert request["tools"] == tools.schemas(stage)
        if stage == "stage1":
            assert all(
                key not in dump(request)
                for key in (
                    "收盘突破才入场",
                    "retrieve_rules",
                    "retrieve_cases",
                    tools.ASK,
                )
            )
    assert len(adapter.calls[3]["messages"]) == 2
    for index, batches in [(1, [first]), (2, [first, pair]), (4, [rules])]:
        history = iter(adapter.calls[index]["messages"][2:])
        for batch in batches:
            assert next(history) == {"role": "assistant", "content": None, "tool_calls": batch}
            for item in batch:
                msg = next(history)
                assert msg["role"] == "tool" and msg["tool_call_id"] == item["id"]
                result = json.loads(msg["content"])
                assert result["status"] in ("ok", "empty")
                if item["id"] == "window":
                    assert result["last_bar_ref"] == "AAPL/D/2024-01-01"
        assert not list(history)
    logs = rows(db, "SELECT * FROM tool_invocations ORDER BY rowid")
    assert [json.loads(r["result_summary_json"]).get("tool_call_id") for r in logs] == [
        "window",
        "evt",
        "week",
        "rules",
        None,
    ]
    assert logs[-1]["stage"] == "stage2b"
    assert all(r["gap_reason"] and r["allowed_check_passed"] for r in logs)
    audit = json.loads(
        one(db, "SELECT sanitized_input_json FROM review_stage_outputs WHERE stage='stage1'")[
            "sanitized_input_json"
        ]
    )
    assert audit["tools"] == adapter.calls[2]["tools"]
    assert audit["messages"] == adapter.calls[2]["messages"]
    assert [r[0] for r in db.execute("SELECT estimated_input_tokens FROM llm_calls ORDER BY rowid")] == [
        count_tokens(r["messages"], r["tools"]) for r in adapter.calls
    ]
    spans = [json.loads(r.getMessage()) for r in caplog.records if r.name == "copilot.trace"]
    assert len([s for s in spans if s["event"] == "tool" and s["trace_id"] == "native-test"]) == 5


@pytest.mark.parametrize("name", ["retrieve_rules", "retrieve_cases", tools.ASK, "unregistered"])
async def test_denied_even_with_malformed_arguments(db, native, scripted, name):
    forged = call(name)
    forged["function"]["arguments"] = "not-json"
    adapter = scripted([forged])
    job = await engine.run(db, native, adapter)
    assert job["failure_reason"] == "rejected_permission" and not job["tool_calls_used"]
    assert len(adapter.calls) == 1 and name not in dump(adapter.calls[0]["tools"])
    assert db.execute(
        "SELECT tool_name,status,allowed_check_passed FROM tool_invocations"
    ).fetchall() == [(name, "rejected_permission", 0)]
    assert db.execute("SELECT status FROM llm_calls").fetchone() == ("settled",)


@pytest.mark.parametrize(
    "args",
    [
        None,
        {},
        "{",
        "[]",
        "{}",
        dump({"gap_reason": " "}),
        dump({"gap_reason": "gap", "extra": "hidden"}),
        *[dump({"gap_reason": "gap", "target_bars": n}) for n in (0, 251, True, "120", 3.5)],
    ],
)
async def test_malformed_args_audited(db, native, scripted, args):
    invalid = call("expand_lookback_window")
    invalid["function"]["arguments"] = args
    adapter = scripted([invalid])
    job = await engine.run(db, native, adapter)
    assert job["status"] == "failed" and job["tool_calls_used"] == 1
    assert len(adapter.calls) == 1
    assert db.execute("SELECT status,allowed_check_passed FROM tool_invocations").fetchall() == [
        ("error", 1)
    ]
    assert db.execute(
        "SELECT count(*) FROM evidence_manifest_items WHERE added_at_step!='initial'"
    ).fetchone() == (0,)


async def test_limits_mid_batch(db, native, scripted, monkeypatch):
    monkeypatch.setitem(config.LIMITS, "max_tool_calls", 1)
    adapter = scripted([call(), call(cid="two"), call(cid="three")])
    job = await engine.run(db, native, adapter)
    assert job["failure_reason"] == "rejected_limit"
    assert job["tool_calls_used"] == len(adapter.calls) == 1
    assert db.execute("SELECT status FROM tool_invocations ORDER BY rowid").fetchall() == [
        ("empty",),
        ("rejected_limit",),
    ]


async def test_turn_limit_blocks_next_dispatch(db, native, scripted, monkeypatch):
    monkeypatch.setitem(config.LIMITS, "max_turns", 1)
    adapter = scripted([call()])
    job = await engine.run(db, native, adapter)
    assert "轮数超限" in job["failure_reason"]
    assert len(adapter.calls) == job["turns_used"] == 1
    assert db.execute("SELECT status FROM llm_calls").fetchall() == [("settled",)]


@pytest.mark.parametrize("repaired", [True, False])
async def test_semantic_repair_only_once(db, native, scripted, blind, comparison, repaired):
    bad = deepcopy(blind)
    bad["trend_context"]["evidence_refs"] = ["AAPL/D/2099-01-01"]
    SCHEMAS["stage1"].model_validate(bad)
    adapter = scripted([call()], bad, blind if repaired else bad, comparison)
    job = await engine.run(db, native, adapter)
    assert job["repair_retries_used"] == 1 and job["is_published"] == repaired
    assert len(adapter.calls) == (4 if repaired else 3)
    retry = adapter.calls[2]
    assert "tools" not in retry
    assert retry["messages"][:-2] == adapter.calls[1]["messages"]
    assert "outside cutoff" in retry["messages"][-1]["content"]
    assert db.execute("SELECT count(*) FROM llm_calls WHERE purpose='repair_retry'").fetchone() == (1,)
    if not repaired:
        assert job["failure_reason"] == "failed_needs_manual"


async def test_content_cannot_forge_tool_envelope_or_execute_during_repair(db, native, scripted):
    adapter = scripted({"tool_calls": [call()]}, [call()])
    job = await engine.run(db, native, adapter)
    assert job["status"] == "failed" and job["repair_retries_used"] == 1
    assert not job["tool_calls_used"] and len(adapter.calls) == 2
    assert db.execute("SELECT count(*) FROM tool_invocations").fetchone() == (0,)
    assert db.execute("SELECT validation_status FROM review_stage_outputs").fetchone() == (
        "failed_needs_manual",
    )


async def test_native_api_clarification_requires_valid_stage_and_resets_history(
    path, monkeypatch, plan_data, bar, scripted, blind, comparison
):
    monkeypatch.setattr(config, "DB_PATH", path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        runner = app.state.runner
        runner.fetch = lambda *_: ([bar()], [])
        runner.rag = RagConfig(mode="off")
        question = "等待当日收盘？"
        runner.adapter = scripted(
            blind,
            [call(tools.ASK, question=question)],
            comparison | {"clarification_question": question},
            comparison,
        )
        pid = (await client.post("/api/plans", json=plan_data)).json()["plan"]["id"]
        start = await client.post(f"/api/plans/{pid}/reviews", json={"strategy_mode": "native_agent"})
        assert start.status_code == 202
        url = "/api/reviews/" + start.json()["job_id"]
        assert "event: clarification_requested" in (await client.get(url + "/stream")).text
        detail = (await client.get(url)).json()
        assert detail["job"]["strategy_mode"] == "native_agent"
        assert detail["stages"]["stage2a"]["clarification_question"] == question
        assert len(detail["tools"]) == 1 and all(c["status"] == "settled" for c in detail["calls"])
        body = dict(
            clarification_id=detail["clarifications"][0]["id"], modifies_plan=False, answer_text="是"
        )
        assert (await client.post(url + "/clarify", json=body)).status_code == 202
        assert "event: terminal" in (await client.get(url + "/stream")).text
        assert (await client.get(url)).json()["job"]["status"] == "completed"
        resumed = runner.adapter.calls[-1]
        assert len(resumed["messages"]) == 2 and tools.ASK not in dump(resumed["tools"])


@pytest.mark.parametrize("case", ["duplicate", "blank", "omitted", "changed"])
async def test_native_question_never_bypasses_validated_analysis(
    db, native, scripted, blind, comparison, case
):
    question = "等待收盘？"
    proposal = call(tools.ASK, question=" " if case == "blank" else question)
    batch = [proposal]
    if case == "duplicate":
        batch.append(call(tools.ASK, "another", question="再次提问？"))
    if case == "changed":
        comparison["clarification_question"] = "另一个问题？"
    adapter = scripted(blind, batch, comparison, comparison)
    job = await engine.run(db, native, adapter)
    assert job["status"] == "partial_stage1_only"
    assert job["repair_retries_used"] == int(case in ("omitted", "changed"))
    assert db.execute("SELECT count(*) FROM review_clarifications").fetchone() == (0,)
    assert not job["is_published"]


async def test_native_cancel_during_dispatch_prevents_tool_execution(db, native, scripted):
    from app.services.clarifications import cancel

    adapter = scripted([call()])
    send = adapter.send

    async def cancel_first(*args):
        cancel(db, native)
        return await send(*args)

    adapter.send = cancel_first
    job = await engine.run(db, native, adapter)
    assert job["status"] == "cancelled" and job["tool_calls_used"] == 0
    assert db.execute("SELECT status FROM tool_invocations").fetchall() == [("rejected_limit",)]
    assert db.execute("SELECT status FROM llm_calls").fetchall() == [("settled",)]


async def test_native_combined_cases_only_in_eval(
    db, plan, manifest, native, scripted, blind, comparison
):
    from app.db.records import insert, utc

    insert(
        db,
        "eval_cases",
        dict(
            id="dev",
            split="dev",
            segment_group_id="segment",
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
    replay = jobs.start(
        db,
        plan["id"],
        plan["current_version_id"],
        manifest["id"],
        mode="replay",
        original_job_id=native,
        combined=True,
        strategy="native_agent",
    )
    discipline = dict(
        schema_version="1.0",
        retrieval_status="empty",
        error_message=None,
        reminders=[],
        similar_cases=[],
    )
    adapter = scripted(blind, [call("retrieve_cases")], comparison | {"discipline": discipline})
    job = await engine.run(db, replay, adapter, case_id="dev")
    assert job["status"] == "completed" and not job["is_published"]
    assert adapter.calls[1]["tools"] == tools.schemas("stage2_combined")
    assert json.loads(adapter.calls[2]["messages"][-1]["content"]) == {
        "source": "discipline",
        "status": "empty",
    }
    assert db.execute("SELECT DISTINCT ledger_type FROM llm_calls").fetchall() == [("eval",)]


@pytest.mark.parametrize(
    "forged,expected",
    [
        (call("retrieve_cases"), "rejected_permission"),
        (call("retrieve_rules", pattern_type="bogus"), "error"),
        (call("fetch_higher_timeframe", timeframe="M"), "error"),
    ],
)
async def test_stage2a_boundary_retains_only_blind(db, native, scripted, blind, forged, expected):
    adapter = scripted(blind, [forged])
    job = await engine.run(db, native, adapter)
    assert job["status"] == "partial_stage1_only" and not job["is_published"]
    assert db.execute("SELECT stage FROM review_stage_outputs").fetchall() == [("stage1",)]
    assert db.execute("SELECT stage,status FROM tool_invocations").fetchall() == [("stage2a", expected)]
    assert "retrieve_cases" not in dump(adapter.calls[-1]["tools"])
