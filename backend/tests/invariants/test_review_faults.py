"""Replay schema-valid model errors through the review engine and publication gate."""

import asyncio
from copy import deepcopy

import pytest
from app.domain.schemas import SCHEMAS
from app.harness import engine

BAR = "AAPL/D/2024-01-01"
LOW = dict(label="first_low", bar_ref=BAR, price="8")


@pytest.mark.parametrize(
    "stage,mutate",
    [
        pytest.param(
            "stage1",
            lambda b: b["trend_context"].update(evidence_refs=["AAPL/D/2099-01-01"]),
            id="unknown_bar",
        ),
        pytest.param(
            "stage1",
            lambda b: b.update(
                references=[dict(ref_id=BAR, item_kind="bar", record_id="stale")]
            ),
            id="wrong_version",
        ),
        pytest.param(
            "stage1",
            lambda b: b["pattern"].update(components=[LOW | {"price": "12.01"}]),
            id="outside_range",
        ),
        pytest.param(
            "stage1",
            lambda b: b["pattern"].update(components=[LOW, LOW]),
            id="duplicate_low",
        ),
        pytest.param(
            "stage1",
            lambda b: b["pattern"].update(rule_version_ids=["unknown"]),
            id="unknown_rule",
        ),
        pytest.param("stage2a", lambda c: c["conditions"].pop(), id="missing_exit"),
        pytest.param(
            "stage2a",
            lambda c: c["conditions"][0].update(status="pending_close"),
            id="false_pending",
        ),
        pytest.param(
            "stage2a",
            lambda c: c["pattern_verdict"].update(
                final_pattern_name="support_buy", unchanged_from_stage1=False
            ),
            id="unsupported_change",
        ),
    ],
)
@pytest.mark.parametrize("corrected", [False, True], ids=["persistent", "corrected"])
def test_publication_after_fault(
    db, queued, fake, blind, comparison, stage, mutate, corrected
):
    first = stage == "stage1"
    bad = deepcopy(blind if first else comparison)
    mutate(bad)
    SCHEMAS[stage].model_validate(bad)
    script = [] if first else [blind]
    script.append(bad)
    if corrected:
        script.extend([blind, comparison] if first else [comparison])
    else:
        script.append(deepcopy(bad))
    adapter = fake(*script)
    result = asyncio.run(engine.run(db, queued, adapter))
    assert not adapter.script
    assert result["repair_retries_used"] == 1
    assert result["is_published"] == corrected
    if not corrected:
        assert result["failure_reason"] == "failed_needs_manual"
    assert db.execute("SELECT published_review_job_id FROM plans").fetchone() == (
        queued if corrected else None,
    )
