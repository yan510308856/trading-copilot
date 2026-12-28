import json

import httpx
import pytest

from app.config import LIMITS, MODELS
from app.db.records import dump, one
from app.harness import budget, llm_adapter, tools
from app.harness.compactor import count_tokens

MESSAGES = [{"role": "user", "content": "Return JSON"}]
EVENT = {
    "type": "function",
    "id": "call_1",
    "function": {"name": "check_event_risk", "arguments": dump({"gap_reason": "gap"})},
}


@pytest.mark.parametrize("stage", sorted(tools.ALLOW))
def test_stage_schemas_are_minimal_and_deterministic(stage):
    defs = tools.schemas(stage)
    assert defs == tools.schemas(stage)
    assert [d["function"]["name"] for d in defs] == sorted(tools.ALLOW[stage])
    for d in defs:
        assert d["type"] == "function"
        name, schema = d["function"]["name"], d["function"]["parameters"]
        assert schema["additionalProperties"] is False and "gap_reason" in schema["required"]
        if name == "expand_lookback_window":
            assert schema["properties"]["target_bars"]["maximum"] == LIMITS["max_daily_bars"]
        if name == "fetch_higher_timeframe":
            assert schema["properties"]["timeframe"]["const"] == "W"
        if name == tools.ASK:
            assert "question" in schema["required"]


@pytest.mark.anyio
@pytest.mark.parametrize("provider", ["openai", "deepseek"])
async def test_mock_wire_usage_and_budget(db, monkeypatch, provider):
    definitions = tools.schemas("stage1")
    model = MODELS[provider]
    monkeypatch.setenv(provider.upper() + "_API_KEY", "offline-only")
    messages = MESSAGES.copy()
    sent = []

    def respond(request):
        assert not db.in_transaction
        body = json.loads(request.content)
        assert body["messages"] == messages and body["tools"] == definitions
        sent.append(body)
        pending = one(db, "SELECT * FROM llm_calls WHERE status='reserved'")
        estimate = count_tokens(messages, definitions)
        assert estimate > count_tokens(messages)
        assert pending["estimated_input_tokens"] == estimate
        assert pending["reserved_micro_usd"] == budget.upper_bound(
            model, estimate, LIMITS["max_output_tokens"]
        )
        msg = {"tool_calls": [EVENT]} if len(sent) == 1 else {"content": '{"ok":true}', "tool_calls": []}
        usage = dict(
            prompt_tokens=120, completion_tokens=40, completion_tokens_details={"reasoning_tokens": 12}
        )
        if provider == "deepseek":
            usage["prompt_cache_hit_tokens"] = 80
        else:
            usage["prompt_tokens_details"] = {"cached_tokens": 80}
        return httpx.Response(200, json={"usage": usage, "choices": [{"message": msg}]})

    adapter = llm_adapter.ModelAdapter(transport=httpx.MockTransport(respond))
    for turn in (1, 2):
        raw, cid = await llm_adapter.request(
            db, adapter, provider, messages, tools=definitions, purpose="review_stage1"
        )
        if turn == 1:
            assert isinstance(raw, llm_adapter.ToolBatch)
            messages += [raw.model_dump(), {"role": "tool", "tool_call_id": "call_1", "content": "{}"}]
        else:
            assert raw == {"ok": True}
        row = one(db, "SELECT * FROM llm_calls WHERE call_id=?", (cid,))
        assert row["status"] == "settled" and row["actual_reasoning_tokens"] == 12
        amount = budget.cost(model, 120, 40, 80)
        assert row["actual_micro_usd"] == amount and not budget.settle(db, cid, amount)
        assert budget.balance(db)["daily"]["spent_micro_usd"] == turn * amount
    assert len(sent) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["definitions", "history", "balance"])
async def test_budget_gate_before_dispatch(db, monkeypatch, case):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "offline-only")
    adapter = llm_adapter.ModelAdapter(
        httpx.MockTransport(lambda req: pytest.fail("unexpected dispatch"))
    )
    definitions = tools.schemas("stage1")
    messages = MESSAGES.copy()
    huge = "a" * 24000
    if case == "definitions":
        definitions[0]["function"]["description"] = huge
    elif case == "history":
        call = EVENT | {"function": EVENT["function"] | {"arguments": huge}}
        messages += [
            {"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "call_1", "content": "{}"},
        ]
    else:
        bare = budget.upper_bound(
            MODELS["deepseek"], count_tokens(messages), LIMITS["max_output_tokens"]
        )
        budget.configure(db, bare, 0)
    with pytest.raises(budget.BudgetExceededError if case == "balance" else ValueError):
        await llm_adapter.request(
            db, adapter, "deepseek", messages, purpose="review_stage1", tools=definitions
        )
    assert db.execute("SELECT count(*) FROM llm_calls").fetchone() == (0,)


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["duplicate", "invalid", "timeout", "usage"])
async def test_envelope_errors_never_retry_and_preserve_billing(db, monkeypatch, case):
    monkeypatch.setenv("OPENAI_API_KEY", "offline-only")
    sent = []

    def respond(req):
        sent.append(req)
        if case == "timeout":
            raise httpx.ReadTimeout("offline")
        calls = [EVENT, EVENT] if case == "duplicate" else [EVENT | {"type": "other"}]
        usage = dict(
            prompt_tokens=5, completion_tokens=2, prompt_cache_hit_tokens=6 if case == "usage" else 0
        )
        return httpx.Response(
            200, json={"usage": usage, "choices": [{"message": {"tool_calls": calls}}]}
        )

    adapter = llm_adapter.ModelAdapter(httpx.MockTransport(respond))
    with pytest.raises(httpx.ReadTimeout if case == "timeout" else ValueError):
        await llm_adapter.request(
            db, adapter, "openai", MESSAGES, purpose="review_stage1", tools=tools.schemas("stage1")
        )
    assert len(sent) == 1
    expected = "reserved" if case in ("timeout", "usage") else "settled"
    assert db.execute("SELECT status FROM llm_calls").fetchall() == [(expected,)]


def test_compaction_charges_definitions_and_complete_batch(db, bar, monkeypatch):
    from app.harness.compactor import InputLimit, compact
    from app.market import snapshot

    snapshot.capture(db, "AAPL", [bar(i) for i in range(60)])
    evidence = snapshot.read(db, snapshot.freeze(db, "AAPL")["id"])
    definitions = tools.schemas("stage1")
    history = [
        {"role": "assistant", "content": None, "tool_calls": [EVENT]},
        {"role": "tool", "tool_call_id": "call_1", "content": '{"count":0}'},
    ]
    baseline = compact("system", {}, evidence, [], tools=definitions, tool_messages=history)
    cap = baseline["estimated_input_tokens"]
    assert cap == count_tokens(baseline["messages"], definitions)
    monkeypatch.setitem(LIMITS, "max_input_tokens", cap)
    audit = compact(
        "system",
        {"knowledge_cards": ["a" * 500]},
        evidence,
        [],
        tools=definitions,
        tool_messages=history,
    )
    assert audit["kept"] == 60 and audit["kb_trimmed"] == 1
    assert audit["messages"][2:] == history
    with pytest.raises(InputLimit):
        compact(
            "system",
            {},
            evidence,
            [],
            tools=definitions,
            tool_messages=[history[0], history[1] | {"content": "a" * 24000}],
        )


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["unsupported", "above_reserved", "over_output", "invalid_json"])
async def test_native_provider_edge_cases(db, monkeypatch, case):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "offline-only")
    if case == "unsupported":
        monkeypatch.setitem(MODELS["deepseek"], "supports_tool_calling", False)

    def respond(req):
        usage = dict(
            prompt_tokens=100_000 if case == "above_reserved" else 10,
            completion_tokens=LIMITS["max_output_tokens"] + 1 if case == "over_output" else 10,
        )
        return httpx.Response(
            200, json={"usage": usage, "choices": [{"message": {"content": "not JSON"}}]}
        )

    adapter = llm_adapter.ModelAdapter(httpx.MockTransport(respond))
    dispatch = llm_adapter.request(
        db, adapter, "deepseek", MESSAGES, purpose="review_stage1", tools=tools.schemas("stage1")
    )
    if case == "invalid_json":
        raw, _ = await dispatch
        assert raw == "not JSON"
    else:
        with pytest.raises(ValueError):
            await dispatch
    states = {"unsupported": [], "above_reserved": [("conflict_needs_manual",)]}
    assert db.execute("SELECT status FROM llm_calls").fetchall() == states.get(case, [("settled",)])
