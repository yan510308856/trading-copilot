"""Offline HTTP → thread → background task → SQLite → SSE regression tests."""

import asyncio
import json
import threading

import httpx
import pytest

from app import config
from app.main import app
from app.rag.embeddings import FakeEmbeddingProvider
from app.rag.stage1 import RagConfig
from app.rag.store import build
from app.services.job_runner import Runner

pytestmark = pytest.mark.anyio


@pytest.fixture
async def service(monkeypatch, path, bar, plan_data, fake):
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setenv("COPILOT_MAX_CONCURRENT_REVIEWS", "1")
    monkeypatch.setenv("COPILOT_MAX_QUEUED_REVIEWS", "1")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        runner = app.state.runner
        runner.fetch = lambda *_: ([bar()], [])
        runner.adapter = fake()
        runner.rag = RagConfig(mode="off")

        async def start_url():
            result = await client.post("/api/plans", json=plan_data)
            return f"/api/plans/{result.json()['plan']['id']}/reviews"

        yield client, runner, start_url


def records(caplog, trace):
    rows = [json.loads(r.getMessage()) for r in caplog.records if r.name == "copilot.trace"]
    return [r for r in rows if r["trace_id"] == trace]


async def stream(client, started):
    url = "/api/reviews/" + started.json()["job_id"]
    response = await asyncio.wait_for(client.get(url + "/stream"), 4)
    events = [json.loads(x[6:]) for x in response.text.splitlines() if x.startswith("data: ")]
    assert {e["trace_id"] for e in events} == {started.headers["x-trace-id"]}
    assert response.headers["x-trace-id"] == started.headers["x-trace-id"]
    return events[-1]


async def test_fake_review_trace(service, caplog, blind, comparison, fake, tmp_path, plan_data, db):
    client, runner, start_url = service
    index = tmp_path / "fake.sqlite3"
    provider = FakeEmbeddingProvider()
    build(provider, index)
    runner.rag = RagConfig(mode="hybrid_rrf", index_path=index, provider=provider)
    plan_data["original_intent_text"] = "PRIVATE_PLAN"
    blind["trend_context"]["summary"] = "PRIVATE_RESPONSE"
    runner.adapter = fake({"invalid": "PRIVATE_FAILURE"}, blind, comparison)
    send = runner.adapter.send

    async def cached(*args):
        data = await send(*args)
        data["usage"]["prompt_cache_hit_tokens"] = 15
        return data

    runner.adapter.send = cached
    response = await client.post(await start_url(), headers={"X-Trace-ID": "PRIVATE_HEADER"})
    assert response.status_code == 202
    jid = response.json()["job_id"]
    trace = response.headers["x-trace-id"]
    assert (await stream(client, response))["final_status"] == "completed"
    rows = records(caplog, trace)
    assert "PRIVATE" not in json.dumps(rows)
    by_event = {r["event"]: r for r in rows}
    for name in (
        "http",
        "prefetch",
        "snapshot",
        "structure",
        "rag",
        "compact",
        "reserve",
        "llm_http",
        "validation",
        "publish",
        "review",
    ):
        assert by_event[name][name + "_ms"] >= 0
    assert by_event["dequeued"]["queue_wait_ms"] >= 0
    assert by_event["reserve"]["db_wait_ms"] >= 0
    assert by_event["rag"]["cards"] == 3
    assert by_event["review"]["repair_count"] == 1
    assert by_event["publish"]["stage"] == "stage2b" and by_event["publish"]["accepted"]
    assert all(r["job_id"] == jid for r in rows if r["event"] not in ("http", "preparing", "prefetch"))
    settled = [r for r in rows if r["event"] == "settle"]
    assert len(settled) == 3
    for r in settled:
        assert (r["input_tokens"], r["cached_tokens"], r["cache_hit_ratio"]) == (60, 15, 0.25)
        assert (
            r["cost_micro_usd"]
            == db.execute(
                "SELECT actual_micro_usd FROM llm_calls WHERE call_id=?", (r["call_id"],)
            ).fetchone()[0]
        )


async def test_queue_cancel_and_running_settlement(service, fake, blind, comparison, caplog, db):
    client, runner, start_url = service
    runner.adapter = fake(blind, blind, comparison)
    send = runner.adapter.send
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        entered.set()
        await release.wait()
        return await send(*args)

    runner.adapter.send = delayed
    url = await start_url()
    first = await client.post(url)
    await asyncio.wait_for(entered.wait(), 2)
    second = await client.post(await start_url())
    assert second.status_code == 202
    first_url = "/api/reviews/" + first.json()["job_id"]
    second_url = "/api/reviews/" + second.json()["job_id"]
    assert (await client.get(second_url)).json()["job"]["status"] == "queued"
    assert (await client.post(url)).status_code == 429
    assert db.execute("SELECT count(*) FROM review_jobs").fetchone()[0] == 2
    assert (await client.post(first_url + "/cancel")).status_code == 200
    # In-flight usage is still owed, so the executing slot remains occupied.
    assert (await client.post(url)).status_code == 429
    assert (await client.post(second_url + "/cancel")).status_code == 200
    third = await client.post(await start_url())
    assert third.status_code == 202
    assert (await stream(client, second))["final_status"] == "cancelled"
    assert db.execute("SELECT status FROM llm_calls").fetchall() == [("reserved",)]
    release.set()
    assert (await stream(client, third))["final_status"] == "completed"
    assert (await stream(client, first))["final_status"] == "cancelled"
    assert db.execute("SELECT status FROM llm_calls").fetchall() == [("settled",)] * 3
    assert len({r.headers["x-trace-id"] for r in (first, second, third)}) == 3
    for response in (first, second, third):
        logs = records(caplog, response.headers["x-trace-id"])
        assert {r["job_id"] for r in logs if "job_id" in r} == {response.json()["job_id"]}
        event = "queue_cancelled" if response is second else "dequeued"
        assert any(r["event"] == event and r["queue_wait_ms"] >= 0 for r in logs)


async def test_prefetch_counts_toward_capacity_and_preserves_clarification(
    service, fake, blind, comparison, caplog
):
    client, runner, start_url = service
    runner.adapter = fake(blind, comparison | {"clarification_question": "等收盘？"}, comparison)
    started = await client.post(await start_url())
    await stream(client, started)
    url = "/api/reviews/" + started.json()["job_id"]
    cid = (await client.get(url)).json()["clarifications"][0]["id"]
    body = dict(clarification_id=cid, answer_text="是", modifies_plan=False)
    gate = threading.Event()

    def blocked(*args):
        assert gate.wait(4)
        raise httpx.ConnectError("PRIVATE_URL")

    runner.fetch = blocked
    requests = [asyncio.create_task(client.post(await start_url())) for _ in range(2)]
    try:
        async with asyncio.timeout(2):
            while len(runner.tasks) < 2:
                await asyncio.sleep(0.01)
        assert (await client.post(url + "/clarify", json=body)).status_code == 429
        assert (await client.get(url)).json()["clarifications"][0]["status"] == "pending"
    finally:
        gate.set()
    for response in await asyncio.gather(*requests):
        assert response.status_code == 502
        rows = records(caplog, response.headers["x-trace-id"])
        assert "PRIVATE_URL" not in json.dumps(rows)
        assert any(r.get("error_type") == "ConnectError" for r in rows)
    resumed = await client.post(url + "/clarify", json=body)
    assert resumed.status_code == 202 and resumed.headers["x-trace-id"] == started.headers["x-trace-id"]
    assert (await stream(client, resumed))["final_status"] == "completed"


async def test_invalid_limits():
    with pytest.raises(ValueError):
        Runner(max_concurrent=0)
    with pytest.raises(ValueError):
        Runner(max_queue=-1)


@pytest.mark.parametrize("failure", ["http", "cached", "reasoning", "usage_type", "timeout"])
async def test_provider_failures_keep_reservation_and_redact(service, caplog, fake, blind, failure):
    client, runner, start_url = service
    runner.adapter = fake(blind)
    send = runner.adapter.send

    async def fail(*args):
        data = await send(*args)
        if failure == "http":
            raise httpx.HTTPStatusError(
                "PRIVATE_PROVIDER_ERROR",
                request=httpx.Request("POST", "https://example.invalid/PRIVATE_PATH"),
                response=httpx.Response(429),
            )
        if failure == "timeout":
            raise TimeoutError("PRIVATE_TIMEOUT")
        data["usage"].update(
            {
                "cached": {"prompt_cache_hit_tokens": 61},
                "reasoning": {"completion_tokens_details": {"reasoning_tokens": 21}},
                "usage_type": {"prompt_tokens": True},
            }[failure]
        )
        return data

    runner.adapter.send = fail
    started = await client.post(await start_url())
    assert (await stream(client, started))["final_status"] == "failed"
    job = (await client.get("/api/reviews/" + started.json()["job_id"])).json()
    assert [c["status"] for c in job["calls"]] == ["reserved"]
    rows = records(caplog, started.headers["x-trace-id"])
    assert "PRIVATE" not in json.dumps(rows)
    node = "llm_http" if failure in ("http", "timeout") else "settle"
    failed = next(r for r in rows if r["event"] == node)
    assert failed["status"] == "error"
    if failure == "http":
        assert failed["status_code"] == 429
    assert any(r["event"] == "review_error" and r["error_type"] == failed["error_type"] for r in rows)


async def test_disconnect_during_prepare_does_not_orphan_job(service, fake, blind, comparison, db):
    client, runner, start_url = service
    runner.adapter = fake(blind, comparison)
    entered, release = threading.Event(), threading.Event()
    original = runner.fetch

    def paused(*args):
        entered.set()
        assert release.wait(4)
        return original(*args)

    runner.fetch = paused
    task = asyncio.create_task(client.post(await start_url()))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    async with asyncio.timeout(4):
        while runner.tasks:
            await asyncio.sleep(0.01)
    assert db.execute("SELECT status FROM review_jobs").fetchall() == [("completed",)]


async def test_superseded_while_queued_skips_adapter(service, fake, blind, comparison, db):
    client, runner, start_url = service
    runner.adapter = fake(blind, comparison)
    url = await start_url()
    async with runner.slots:
        old = await client.post(url)
        new = await client.post(url)
        assert (await stream(client, old))["final_status"] == "superseded"
    assert (await stream(client, new))["final_status"] == "completed"
    assert db.execute("SELECT DISTINCT job_id FROM llm_calls").fetchall() == [(new.json()["job_id"],)]


async def test_sse_cache_preserves_active_trace_and_replays_evicted_terminal(service, fake, blind, comparison):
    client, runner, start_url = service
    runner.adapter = fake(blind, comparison)
    url = await start_url()
    async with runner.slots:
        long_wait = await client.post(await start_url())
        cancelled = []
        for _ in range(64):
            jid = (await client.post(url)).json()["job_id"]
            cancelled.append(jid)
            assert (await client.post(f"/api/reviews/{jid}/cancel")).status_code == 200
        assert len(runner.events) == 64 and cancelled[0] not in runner.events
        response = await client.get(f"/api/reviews/{cancelled[0]}/stream")
        terminal = json.loads(response.text.split("data: ")[1])
        assert terminal["final_status"] == "cancelled"
        assert terminal["trace_id"] == response.headers["x-trace-id"]
    assert (await stream(client, long_wait))["final_status"] == "completed"
