"""Query-level metrics from the frozen M4 final reports. No model calls."""

from math import ceil
from statistics import mean, median

import pytest

from app.config import ROOT
from app.services.evaluations import archived_items


def cases(run, variant):
    (report,) = (ROOT / "evals/reports").glob(f"m4_*_{run}*.md")
    rows = [r for r in archived_items(report) if r["variant_label"] == variant]
    by_case = {r["eval_case_id"]: r for r in rows}
    assert len(rows) == len(by_case) == 21
    return by_case


def check_pairs(before, after):
    assert before.keys() == after.keys()
    for key, row in before.items():
        other = after[key]
        assert (row["symbol"], row["cutoff_ts"]) == (
            other["symbol"],
            other["cutoff_ts"],
        )


def test_full_retrieval():
    before = cases("14d9e8ea", "retrieval")
    after = cases("2effc5d6", "retrieval")
    check_pairs(before, after)
    for group, expected in [(before, 11), (after, 21)]:
        for row in group.values():
            assert row["required"] == row["cites"] == len(set(row["refs"])) == 3
            assert row["hits"] + row["missing"] == 3
        count = sum(r["missing"] == 0 for r in group.values())
        print("All three required cases found:", count, "/21")
        assert count == expected


def test_strategy_failures():
    fixed = cases("d186ad63", "deepseek_fixed")
    agent = cases("d186ad63", "deepseek_agent")
    check_pairs(fixed, agent)
    for group, expected in [(fixed, 1), (agent, 4)]:
        count = sum(
            r["outcome_bucket"] in {"failed", "timeout"} for r in group.values()
        )
        print("Failures or timeouts:", count, "/21")
        assert count == expected


def test_real_request_archive():
    # An item may reuse an entire job or just a seeded blind stage.
    rows = [
        r
        for report in (ROOT / "evals/reports").glob("m4_*.md")
        for r in archived_items(report)
        if r["review_job_id"] and not r.get("reused")
    ]
    assert len(rows) == len({r["review_job_id"] for r in rows}) == 503
    calls = [cid for r in rows for cid in r["call_ids"]]
    assert len(calls) == len(set(calls)) == 655
    assert sum(r["cost_micro_usd"] for r in rows) == 883739
    assert sum(bool(r["blind_source"]) for r in rows) == 330
    errors = [error for r in rows for error in r["errors"]]
    assert len(errors) == 52
    for prefix, count in {
        "[": 10,
        "references:": 7,
        "components: invalid": 1,
        "components: MU/": 3,
        "entry: require": 2,
        "invalid:": 11,
        "pattern_verdict:": 18,
    }.items():
        assert sum(error.startswith(prefix) for error in errors) == count
    assert sum(r["reason"] == "failed_needs_manual" for r in rows) == 13
    # errors are flattened. Only SQL can distinguish two failures in one
    # stage from a repaired stage followed by a new failure in another.
    expected = {
        ("05", "deepseek_fixed"): (279, 279, 22, 14, 6),
        ("05", "openai_fixed"): (78, 78, 7, 6, 5),
        ("05", "deepseek_agent"): (76, 76, 4, 4, 4),
        ("06", "deepseek_fixed"): (130, 129, 7, 6, 4),
        ("06", "openai_fixed"): (44, 44, 2, 2, 2),
        ("06", "deepseek_agent"): (48, 47, 10, 7, 4),
    }
    for (hour, arm), counts in expected.items():
        group = [
            r
            for r in rows
            if f"T{hour}:" in r["eval_run_id"]
            and (
                r["variant_label"]
                if r["variant_label"] in ("openai_fixed", "deepseek_agent")
                else "deepseek_fixed"
            )
            == arm
        ]
        affected = [r for r in group if r["errors"]]
        assert (
            sum(len(r["call_ids"]) for r in group),
            sum(len(r["input_hashes"]) - bool(r["blind_source"]) for r in group),
            sum(len(r["errors"]) for r in group),
            len(affected),
            sum(
                r["outcome_bucket"] in ("scored", "insufficient_data") for r in affected
            ),
        ) == counts
    retest = (ROOT / "evals/reports/retest.md").read_text(encoding="utf-8")
    assert "已核销中输入未超过估算安全上界 220/220" in retest


@pytest.mark.parametrize(
    "arm,all_ms,completed_ms",
    [
        (
            "deepseek_fixed",
            (21, 11486, 14541.81, 40078, 47065),
            (20, 11380.5, 14625.40, 40078, 47065),
        ),
        (
            "deepseek_agent",
            (21, 12212, 15314.76, 20045, 45010),
            (17, 11779, 13394.35, 20045, 20045),
        ),
    ],
)
def test_strategy_latency(arm, all_ms, completed_ms):
    rows = list(cases("d186ad63", arm).values())
    completed = [
        r for r in rows if r["outcome_bucket"] in ("scored", "insufficient_data")
    ]
    for group, expected in [(rows, all_ms), (completed, completed_ms)]:
        t = sorted(r["latency_ms"] for r in group)
        assert (
            len(t),
            median(t),
            round(mean(t), 2),
            t[ceil(0.95 * len(t)) - 1],
            max(t),
        ) == expected


def test_slowest_fixed_jobs():
    fixed = cases("d186ad63", "deepseek_fixed")
    original = cases("af892b05", "deepseek_fixed")
    for key, row in fixed.items():
        assert row["reused"] == original[key]["id"]
        assert row["baseline_cost"] == original[key]["cost_micro_usd"]
        assert row["call_ids"] == original[key]["call_ids"]
    slow = sorted(fixed.values(), key=lambda r: -r["latency_ms"])[:3]
    assert [
        (
            r["eval_case_id"],
            r["latency_ms"],
            r["tool_calls_count"],
            len(r["call_ids"]),
            r["errors"],
        )
        for r in slow
    ] == [
        ("final-12", 47065, 2, 2, []),
        ("final-08", 40078, 4, 2, []),
        ("final-10", 15861, 3, 2, []),
    ]


@pytest.mark.parametrize(
    "run,arm,micro,completed,entry,negative,citations",
    [
        ("af892b05", "deepseek_fixed", 74068, 20, 18, 11, (549, 551)),
        ("af892b05", "openai_fixed", 42297, 21, 19, 12, (289, 289)),
        ("d186ad63", "deepseek_agent", 80219, 17, 15, 9, (480, 483)),
    ],
)
def test_cost_and_quality(run, arm, micro, completed, entry, negative, citations):
    rows = list(cases(run, arm).values())
    assert not any(r.get("reused") for r in rows)
    assert sum(r["cost_micro_usd"] for r in rows) == micro
    scored = [r for r in rows if r["outcome_bucket"] == "scored"]
    assert (
        len(scored) + sum(r["outcome_bucket"] == "insufficient_data" for r in rows)
        == completed
    )
    assert len(scored) == entry
    assert all(r["signal"]["entry"] == r["facts"]["entry"][0] for r in scored)
    negatives = [r for r in scored if r["case_category"] in ("pending", "invalidated")]
    assert len(negatives) == negative
    assert all(r["shown"][1] != "formed" for r in negatives)
    assert tuple(sum(r.get(k, 0) for r in rows) for k in ("hits", "cites")) == citations
