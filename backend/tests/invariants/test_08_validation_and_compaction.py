import asyncio
import json

import pytest
from app.config import LIMITS
from app.db.records import dump, rows
from app.domain.schemas import Condition
from app.harness import engine, validator
from app.harness.compactor import InputLimit, compact, count_tokens
from app.market import snapshot


@pytest.mark.parametrize(
    "state,expected",
    [("forming", "pending_close"), ("closed_pending_final", "pending_final_data"), ("final", "met")],
)
def test_close_per_condition(state, expected, comparison):
    spec = dict(requires_close=True, threshold_price="10.999999999999999999999", operator=">")
    bars = {
        "today": dict(close_price="11", bar_status=state),
        "history": dict(close_price="10", bar_status="final"),
    }
    item = Condition(**comparison["conditions"][0])
    for ref, want in [("today", expected), ("history", "not_met")]:
        spec["bar_ref"] = ref
        item.evidence_refs = [ref]
        for status in ("met", "not_met", "pending_close", "pending_final_data", "ambiguous"):
            item.status = status
            if status == want:
                validator.check_condition(item, spec, bars)
            else:
                with pytest.raises(ValueError):
                    validator.check_condition(item, spec, bars)


@pytest.mark.parametrize("repair", [True, False])
def test_fake_ref(db, queued, fake, blind, comparison, repair):
    bad = blind | {"trend_context": blind["trend_context"] | {"evidence_refs": ["MADE_UP"]}}
    adapter = fake(bad, blind if repair else bad, comparison)
    final = asyncio.run(engine.run(db, queued, adapter))
    assert final["repair_retries_used"] == 1 and final["turns_used"] == (3 if repair else 2)
    assert "correct_fields" in dump(adapter.calls[1])
    assert db.execute(
        "SELECT count(*) FROM llm_calls WHERE purpose='repair_retry' AND status='settled'"
    ).fetchone() == (1,)
    attempts = rows(db, "SELECT * FROM review_stage_outputs WHERE stage='stage1' ORDER BY seq_no")
    assert attempts[-1]["validation_status"] == ("repaired_passed" if repair else "failed_needs_manual")
    assert final["is_published"] == repair


def test_flip(db, queued, fake, blind, comparison):
    comparison["pattern_verdict"]["final_pattern_name"] = "support_buy"
    final = asyncio.run(engine.run(db, queued, fake(blind, comparison, comparison)))
    assert final["status"] == "partial_stage1_only" and final["failure_reason"] == "failed_needs_manual"


def test_compaction(db, bar):
    bars = [bar(i, high_price=str(12 + i % 13), low_price=str(8 - i % 5)) for i in range(250)]
    weekly = [b | {"timeframe": "W"} for b in bars[4::5]]
    event = dict(
        event_type="other",
        title="反证",
        summary="事件",
        source_name="test",
        source_version="1",
        published_at=bars[6]["observed_at"],
    )
    snapshot.capture(db, "AAPL", bars + weekly, [event])
    mid = snapshot.freeze(db, "AAPL")["id"]
    for step in ("expand_lookback_window", "fetch_higher_timeframe", "check_event_risk"):
        snapshot.expand(db, mid, step)
    evidence = snapshot.read(db, mid)
    assert len(evidence["bars"]) == 300
    card = dict(
        tool_name="check_event_risk", record_ids=[evidence["events"][0]["id"]], counter_reasons=["关键反证"]
    )
    result = compact("system", {}, evidence, [{"card": card, "payload": "x" * 15000}])
    assert result["estimated_input_tokens"] <= LIMITS["max_input_tokens"] and result["folded"]
    data = json.loads(result["messages"][1]["content"])
    assert data["history"] == [card] and data["market"]["events"][0]["title"] == "反证"
    sent = {
        (result["record_map"][alias], kind, price, state, change)
        for alias, kind, price, state, change in data["market"]["swings"]
    }
    assert {
        (s["record_id"], s["kind"], s["price"], s["status"], s["change_pct"])
        for s in evidence["expanded_swings"]
    } <= sent
    assert result["kept"] >= 5
    with pytest.raises(InputLimit):
        compact("system", {}, evidence, [{"card": {"counter_reasons": ["证" * 13000]}}])


def test_transport_alias_is_bound_to_version(db, manifest, blind):
    evidence = snapshot.read(db, manifest["id"])
    bar = evidence["bars"][0]
    mapping = {"b47": bar["id"]}
    blind["trend_context"]["evidence_refs"] = ["b47"]
    blind["references"] = [dict(ref_id="b47", record_id="b47", item_kind="bar")]
    valid = validator.validate("stage1", engine.resolve(blind, mapping, evidence), evidence, [])
    assert valid["trend_context"]["evidence_refs"] == [bar["bar_ref"]]
    assert valid["references"][0]["record_id"] == bar["id"]
    assert blind["references"][0]["ref_id"] == "b47"
    blind["references"][0]["record_id"] = "b48"
    with pytest.raises(ValueError):
        validator.validate("stage1", engine.resolve(blind, mapping, evidence), evidence, [])


def test_initial_sixty_and_level_three(db, bar):
    snapshot.capture(db, "AAPL", [bar(i) for i in range(60)])
    evidence = snapshot.read(db, snapshot.freeze(db, "AAPL")["id"])
    assert compact("x" * 4000, {}, evidence, [])["kept"] == 60
    assert compact("x" * 11000, {}, evidence, [])["kept"] == 60
    result = compact("证" * 11400, {}, evidence, [])
    assert 5 <= result["kept"] < 20 and result["estimated_input_tokens"] <= 12000


def test_real_new_evidence_only(db, bar, blind, comparison):
    snapshot.capture(db, "AAPL", [bar(), bar(1)])
    evidence = snapshot.read(db, snapshot.freeze(db, "AAPL")["id"])
    verdict = comparison["pattern_verdict"]
    verdict.update(final_structure_status="formed", unchanged_from_stage1=False)
    conditions = [dict(id=k) for k in ("e", "x")]
    for ref in ["AAPL/D/2024-01-01", "fake", "AAPL/D/2024-01-02"]:
        verdict["new_evidence_or_rule_refs"] = [ref]
        if ref.endswith("02"):
            validator.validate(
                "stage2a",
                comparison,
                evidence,
                [],
                conditions=conditions,
                blind=blind,
                blind_refs=["AAPL/D/2024-01-01"],
            )
        else:
            with pytest.raises(ValueError):
                validator.validate(
                    "stage2a",
                    comparison,
                    evidence,
                    [],
                    conditions=conditions,
                    blind=blind,
                    blind_refs=["AAPL/D/2024-01-01"],
                )


def test_default_daily_target_with_two_references(db, plan, bar, blind, comparison, fake):
    from app.db.repositories import jobs

    first, latest = "AAPL/D/2024-01-01", "AAPL/D/2024-01-02"
    jid = jobs.prepare_live(db, plan["id"], lambda *_: ([bar(), bar(1, bar_status="forming")], []))
    comparison["conditions"][0].update(status="pending_close", evidence_refs=[first, latest])
    adapter = fake(blind, comparison)
    result = asyncio.run(engine.run(db, jid, adapter))
    assert result["status"] == "completed" and len(adapter.calls) == 2
    facts = json.loads(adapter.calls[1]["messages"][1]["content"])["program_facts"]["e"]
    assert facts[0] == "pending_close" and latest in facts[1]
    bars = {latest: bar(1, bar_status="forming"), first: bar(), "AAPL/W/2024-01-05": bar(4, timeframe="W")}
    item = Condition(**comparison["conditions"][0])
    item.evidence_refs = [first]
    with pytest.raises(ValueError, match=latest):
        validator.check_condition(item, dict(requires_close=True), bars)
    item.evidence_refs = [first, latest]
    item.status = "met"
    validator.check_condition(item, dict(threshold_price="10", operator=">"), bars)
    assert validator.target_ref(dict(threshold_price="10"), bars) == latest


def test_wedge_labels_and_prompt():
    from app.domain.schemas import Component

    labels = Component.model_json_schema()["properties"]["label"]["enum"]
    assert set(labels) == set(
        "first_low second_low neckline_high push_1 push_2 push_3 bounce_1 bounce_2 support_level support_touch breakout_or_reversal_bar".split()
    )
    prompt = engine.prompt("stage1", False)
    assert "six components and six references" in prompt and all(label in prompt for label in labels)


def test_mixed_token_estimate():
    assert count_tokens([{"content": "abc中文"}]) == 64 + 16 + 2 + 2
    assert count_tokens([{"content": "A" * 20000}]) == 10080


def test_free_text_aliases():
    ref = "BE/D/2026-12-17"
    evidence = {"bars": [{"id": "row59", "bar_ref": ref}]}
    fields = (
        "summary",
        "key_level_behavior",
        "explanation",
        "objective_delta_reason",
        "clarification_question",
    )
    raw = {
        **dict.fromkeys(fields, "仅b59"),
        "advice": [{"text": "当前仅b59候选高点，sub59 b999 b59a _b59 b59_"}],
        "data_gaps": ["b59与b59"],
        "condition_id": "b59",
    }
    result = engine.resolve(raw, {"b59": "row59"}, evidence)
    assert (
        result["advice"][0]["text"] == f"当前仅{ref}候选高点，sub59 b999 b59a _b59 b59_"
    )
    assert result["data_gaps"] == [f"{ref}与{ref}"]
    assert all(result[key] == f"仅{ref}" for key in fields)
    assert result["condition_id"] == "b59"


@pytest.mark.parametrize(
    "pattern,labels,indices,error",
    [
        (
            "double_bottom",
            "first_low neckline_high second_low",
            [0, 3, 2],
            r"neckline_high .*2026-12-17.*second_low .*2026-12-11",
        ),
        (
            "three_push_wedge",
            "push_1 bounce_1 push_2",
            [0, 2, 1],
            r"bounce_1 .*2026-12-11.*push_2 .*2026-12-03",
        ),
        (
            "support_buy",
            "support_level support_touch",
            [2, 1],
            r"support_level .*2026-12-11.*support_touch .*2026-12-03",
        ),
        (
            "double_bottom",
            "first_low first_low",
            [0, 2],
            r"duplicate first_low .*2026-11-25.*2026-12-11",
        ),
        ("double_bottom", "first_low second_low", [0, 0], "first_low .* < second_low"),
        (
            "double_bottom",
            "first_low neckline_high second_low breakout_or_reversal_bar",
            [0, 1, 2, 2],
            None,
        ),
        ("double_bottom", "second_low first_low", [2, 0], None),
        ("double_bottom", "first_low second_low", [5, 2], None),
        (
            "three_push_wedge",
            "push_1 bounce_1 push_2 bounce_2 push_3 breakout_or_reversal_bar",
            [0, 1, 2, 3, 4, 4],
            None,
        ),
        (
            "support_buy",
            "support_level support_touch breakout_or_reversal_bar",
            [1, 2, 2],
            None,
        ),
    ],
)
def test_component_order(blind, bar, pattern, labels, indices, error):
    dates = [
        "2026-11-25",
        "2026-12-03",
        "2026-12-11",
        "2026-12-17",
        "2026-12-18",
        "2026-12-18",
    ]
    bars = []
    for i, day in enumerate(dates):
        frame = "W" if i == 5 else "D"
        bars.append(
            bar(
                id=str(i),
                symbol="BE",
                bar_ref=f"BE/{frame}/{day}",
                timeframe=frame,
                trade_date=day,
                observed_at=day,
                first_seen_at=day,
                time_verified=True,
            )
        )
    evidence = dict(
        bars=bars,
        events=[],
        manifest=dict(symbol="BE", cutoff_ts=dates[-1], provenance_mode="live"),
    )
    blind["trend_context"]["evidence_refs"] = [bars[0]["bar_ref"]]
    blind["pattern"].update(
        name=pattern,
        components=[
            dict(label=label, bar_ref=bars[i]["bar_ref"], price="10")
            for label, i in zip(labels.split(), indices, strict=True)
        ],
    )
    if error:
        with pytest.raises(ValueError, match=error):
            validator.validate("stage1", blind, evidence, [])
    else:
        assert validator.validate("stage1", blind, evidence, []) == blind
