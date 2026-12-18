import httpx
import pytest
from app import config
from app.db.records import one, utc
from app.harness import budget, engine
from app.main import app
from app.retrieval.importer import Review, import_reviews


@pytest.mark.anyio
async def test_sse_snapshot_and_profile(path, db, monkeypatch, plan_data, bar, blind, comparison, fake):
    monkeypatch.setattr(config, "DB_PATH", path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        runner = app.state.runner
        runner.adapter = fake(
            blind,
            comparison | {"clarification_question": "等收盘？"},
            comparison,
            {"summary_text": "注意提前入场"},
        )

        def fetch(symbol, limit):
            assert symbol == "AAPL" and limit == 250
            return [bar()], []

        runner.fetch = fetch
        pid = (await client.post("/api/plans", json=plan_data)).json()["plan"]["id"]
        jid = (await client.post(f"/api/plans/{pid}/reviews")).json()["job_id"]
        url = f"/api/reviews/{jid}"
        first = (await client.get(url + "/stream")).text
        assert first.count("event: clarification_requested") == 1
        snapshot = (await client.get(url)).json()
        assert snapshot["job"]["status"] == "awaiting_clarification"
        cid = snapshot["clarifications"][0]["id"]
        response = await client.post(
            url + "/clarify", json=dict(clarification_id=cid, answer_text="是", modifies_plan=False)
        )
        assert response.status_code == 202
        stream = (await client.get(url + "/stream")).text
        assert "clarification_requested" not in stream
        assert "stage2a_clarified" in stream
        assert {line[7:] for line in (first + stream).splitlines() if line.startswith("event: ")} == {
            "job_status",
            "evidence_ready",
            "tool_call",
            "budget_update",
            "stage_saved",
            "clarification_requested",
            "terminal",
        }
        stages = (await client.get(url)).json()["stages"]
        assert stages["stage2b"]["retrieval_status"] == "empty" and "stage2a_clarified" in stages
        assert (await client.post(url + "/cancel")).status_code == 422
        body = dict(deviation_type="early")
        assert (await client.post("/api/profiles/draft", json=body)).status_code == 422
        import_reviews(
            db,
            [
                Review(
                    symbol="AAPL",
                    pattern_type="double_bottom",
                    trade_occurred_at=utc(),
                    authored_at=utc(),
                    body_text="提前入场",
                    source_system="import_csv",
                    source_record_id=str(i),
                    deviation_tags_json=["early"],
                    deviation_confirmed_at=utc(),
                )
                for i in range(3)
            ],
        )
        assert (await client.post("/api/profiles/draft", json=body)).status_code == 200
        assert (
            one(db, "SELECT ledger_type FROM llm_calls WHERE purpose='profile_draft'")["ledger_type"]
            == "daily"
        )
        assert (await client.get("/api/profiles")).json()[0]["status"] == "draft"


@pytest.mark.anyio
async def test_timeout_preserves_hold(db, queued, fake):
    adapter = fake(TimeoutError())
    final = await engine.run(db, queued, adapter)
    assert final["status"] == "failed" and len(adapter.calls) == 1
    assert budget.balance(db)["daily"]["reserved_micro_usd"] > 0


@pytest.mark.anyio
async def test_cancel_during_http(db, queued, fake, blind):
    from app.services.clarifications import cancel

    adapter = fake(blind)
    send = adapter.send

    async def during(provider, body):
        assert not db.in_transaction and one(db, "SELECT status FROM llm_calls")["status"] == "reserved"
        cancel(db, queued)
        return await send(provider, body)

    adapter.send = during
    result = await engine.run(db, queued, adapter)
    assert result["status"] == "cancelled" and len(adapter.calls) == 1
    assert one(db, "SELECT status FROM llm_calls")["status"] == "settled"
    assert not one(db, "SELECT validated_output_json FROM review_stage_outputs")["validated_output_json"]


@pytest.mark.anyio
async def test_combined_eval(db, plan, manifest, blind, comparison, fake):
    from app.db.records import insert
    from app.db.repositories import jobs

    original = jobs.start(db, plan["id"], plan["current_version_id"], manifest["id"])
    with pytest.raises(ValueError):
        jobs.start(db, plan["id"], plan["current_version_id"], manifest["id"], combined=True)
    insert(
        db,
        "eval_cases",
        dict(
            id="dev",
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
    jid = jobs.start(
        db,
        plan["id"],
        plan["current_version_id"],
        manifest["id"],
        combined=True,
        mode="replay",
        original_job_id=original,
    )
    discipline = dict(
        schema_version="1.0", retrieval_status="empty", error_message=None, reminders=[], similar_cases=[]
    )
    adapter = fake(blind, comparison | dict(discipline=discipline))
    final = await engine.run(db, jid, adapter, case_id="dev")
    assert final["status"] == "completed" and not final["is_published"]
    assert len(adapter.calls) == 2 and budget.balance(db)["daily"]["spent_micro_usd"] == 0


@pytest.mark.anyio
async def test_agent_limit(db, plan, manifest, fake):
    from app.db.repositories import jobs

    jid = jobs.start(db, plan["id"], plan["current_version_id"], manifest["id"], strategy="agent")
    action = dict(action_type="call_tool", tool_name="check_event_risk", gap_reason="查事件")
    final = await engine.run(db, jid, fake(*([action] * 8)))
    assert final["status"] == "failed" and final["turns_used"] == final["tool_calls_used"] == 6
    assert db.execute("SELECT count(*) FROM llm_calls").fetchone() == (6,)


@pytest.mark.anyio
async def test_retrieval_error_distinct_from_empty(db, queued, fake, blind, comparison):
    from app.services.job_runner import detail

    db.execute("ALTER TABLE review_versions RENAME TO unavailable_reviews")
    result = await engine.run(db, queued, fake(blind, comparison))
    assert result["status"] == "completed"
    stage = detail(db, queued)["stages"]["stage2b"]
    assert stage["retrieval_status"] == "error" and stage["error_message"]


@pytest.mark.anyio
async def test_script_only_enters_supplement(db, plan, manifest, fake, blind, comparison):
    from app.db.records import dump, insert
    from app.db.repositories import jobs

    original = jobs.start(db, plan["id"], plan["current_version_id"], manifest["id"])
    insert(
        db,
        "eval_cases",
        dict(
            id="dev",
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
            scripted_clarification_json=dump(dict(answered_at=utc(), answer_text="AFTER_CUTOFF")),
        ),
    )
    jid = jobs.start(
        db, plan["id"], plan["current_version_id"], manifest["id"], mode="replay", original_job_id=original
    )
    adapter = fake(blind, comparison | dict(clarification_question="等收盘？"), comparison)
    final = await engine.run(db, jid, adapter, case_id="dev")
    assert final["status"] == "completed" and len(adapter.calls) == 3
    assert "AFTER_CUTOFF" not in dump(adapter.calls[:2]) and "AFTER_CUTOFF" in dump(adapter.calls[-1])


def test_read_only_prefetch(db, plan, bar):
    from app.db.repositories import jobs
    from app.market import snapshot

    def fetch(symbol, limit):
        assert limit == 250 and not db.in_transaction
        daily = [bar(i) for i in range(limit)]
        event = dict(
            event_type="dividend",
            title="event",
            summary="fact",
            published_at=daily[1]["observed_at"],
            source_name="offline",
            source_version="1",
        )
        return daily + [b | {"timeframe": "W"} for b in daily[4::5]], [event]

    jid = jobs.prepare_live(db, plan["id"], fetch)
    job = engine.current(db, jid)
    assert db.execute(
        "SELECT count(*) FROM market_bars WHERE first_seen_at<=?", (job["cutoff_ts"],)
    ).fetchone() == (300,)
    assert db.execute(
        "SELECT count(*) FROM market_events WHERE first_seen_at<=?", (job["cutoff_ts"],)
    ).fetchone() == (1,)
    e = snapshot.read(db, job["manifest_id"])
    assert len(e["bars"]) == 60 and not e["events"]


@pytest.mark.anyio
async def test_real_adapter_transport_offline(db, monkeypatch):
    import json

    from app.harness.llm_adapter import ModelAdapter, request

    for provider in ("deepseek", "openai"):
        monkeypatch.setenv(provider.upper() + "_API_KEY", "offline")

        def respond(req):
            body = json.loads(req.content)
            assert not db.in_transaction
            assert one(db, "SELECT status FROM llm_calls ORDER BY rowid DESC")["status"] == "reserved"
            assert (
                body[config.MODELS[provider]["max_output_param_name"]] == config.LIMITS["max_output_tokens"]
            )
            return httpx.Response(
                200,
                json={
                    "id": "fixture",
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 20,
                        "prompt_tokens_details": {"cached_tokens": 40},
                    },
                    "choices": [{"message": {"content": "{}"}}],
                },
            )

        adapter = ModelAdapter(transport=httpx.MockTransport(respond))
        _, cid = await request(
            db,
            adapter,
            provider,
            [{"role": "user", "content": "JSON"}],
            purpose="eval_run",
            ledger_type="eval",
        )
        assert one(db, "SELECT actual_micro_usd FROM llm_calls WHERE call_id=?", (cid,))[
            "actual_micro_usd"
        ] == budget.cost(config.MODELS[provider], 100, 20, 40)
