from decimal import Decimal
import pytest

from app.domain.structures import structure_facts, recency
from app.harness import validator
from app.market import snapshot
from evals import rag_stage1_ablation as base
from evals.rag_structure_eval import apple


def case(cid):
    return next(c for c in base.cases() if c["id"] == cid)


def facts(c):
    m = base.market(c)
    return structure_facts(
        bars=m["bars"], swings=[p for p in m["swings"] if p["status"] == "confirmed"]
    )


def test_b23_stale_pair_and_recent_round_trip():
    f = facts(case("B23"))
    old = f["prior_stale_pair"]
    assert old["second_low"]["trade_date"] == "2025-11-21"
    assert (
        old["bars_since_second_low"] == 25
        and old["recency_status"] == "stale_historical"
    )
    new = f["double_bottom_candidate"]
    assert (
        new["bars_since_second_low"] == 15
        and new["recency_status"] == "stale_historical"
    )
    assert (
        new["max_gain_since_second_low_pct"] == 14.61
        and new["drawdown_from_post_peak_pct"] == 8.9
    )


def test_b13_latest_endpoint_is_not_a_confirmed_pivot():
    f = facts(case("B13"))
    assert f["double_bottom_candidate"]["second_low"]["trade_date"] == "2025-04-07"
    assert f["latest_bar_interval"]["exact_neckline"] == dict(
        bar_ref="GOOGL/D/2025-04-14",
        trade_date="2025-04-14",
        price="161.72000122070312",
        record_id="b55",
    )


@pytest.mark.parametrize("idx,signal,age", [(0, False, 2), (1, True, 4)])
def test_apple(idx, signal, age):
    m = apple()[idx]
    f = facts(m)
    w = f["three_push_wedge_candidate"]
    assert [
        w[k]["trade_date"]
        for k in ("push_1", "bounce_1", "push_2", "bounce_2", "push_3")
    ] == ["2025-12-23", "2026-01-02", "2026-01-08", "2026-01-14", "2026-01-20"]
    assert w["extensions_narrowing"] and w["bars_since_push_3"] == age
    assert w["recency_status"] == "recent"
    assert w["push_3"]["record_id"] == f"b{59 - age}"
    b = f["latest_signal_bar"]
    assert (
        b["reversal_signal_present"] is signal and b["close_above_prior_high"] is signal
    )
    assert b["record_id"] == "b59" and b["price"] == str(m["window"][-1]["close_price"])
    assert b["body_direction"] == ("bullish" if signal else "bearish")
    assert b["volume_ratio_20d"] == round(
        m["window"][-1]["volume"] * 20 / sum(b["volume"] for b in m["window"][-21:-1]),
        3,
    )


def test_volume_ratio_requires_today_and_twenty_prior_volumes():
    c = apple()[1]
    for i in (-21, -1):
        window = c["window"].copy()
        window[i] = window[i] | {"volume": None}
        bar = facts(c | {"window": window})["latest_signal_bar"]
        assert bar["volume_ratio_20d"] is None
        assert bar["reversal_signal_present"] is True


def test_blind_only_and_no_future_confirmation():
    m = base.market(apple()[1])
    with pytest.raises(TypeError):
        structure_facts(**m, plan={})
    with pytest.raises(ValueError, match="confirmed"):
        structure_facts(**m)
    confirmed = [s for s in m["swings"] if s["status"] == "confirmed"]
    with pytest.raises(ValueError, match="non-market"):
        structure_facts(bars=m["bars"], swings=[confirmed[0] | {"plan": {}}])
    with pytest.raises(ValueError, match="non-market"):
        structure_facts(bars=[m["bars"][0] | {"future_close": 10}], swings=[])
    with pytest.raises(ValueError, match="confirmed"):
        structure_facts(bars=m["bars"], swings=[confirmed[0] | {"price": "1"}])
    with pytest.raises(ValueError, match="confirmed"):
        structure_facts(bars=m["bars"][:-4], swings=confirmed)
    with pytest.raises(ValueError, match="daily"):
        structure_facts(bars=[m["bars"][0] | {"timeframe": "W"}], swings=[])
    for status in ("forming", "closed_pending_final"):
        bars = m["bars"][:-1] + [m["bars"][-1] | dict(bar_status=status)]
        result = structure_facts(bars=bars, swings=confirmed)["latest_signal_bar"]
        assert (
            not result["reversal_signal_present"]
            and result["close_above_prior_high"] is None
        )


@pytest.mark.parametrize(
    "low,close,status",
    [
        ("8.1", "10", "approaching"),
        ("7", "9", "intraday_touch_reclaimed"),
        ("7", "7.5", "closed_below_broken"),
    ],
)
def test_retest(bar, low, close, status):
    bars = [bar(i, id=str(i), low_price=("8" if i == 2 else "9")) for i in range(60)]
    bars[-1].update(low_price=low, close_price=close)
    f = facts(dict(window=bars, symbol="TSLA", cutoff_ts=bars[-1]["observed_at"]))
    assert f["support_retest_candidate"]["touch_status"] == status
    assert f["three_push_wedge_candidate"] is None


def test_recency_boundary(bar):
    bars = [bar(i, high_price="11") for i in range(17)]
    assert recency(bars, 1)[1]["recency_status"] == "recent"
    assert recency(bars, 0)[1]["recency_status"] == "stale_historical"


@pytest.mark.parametrize(
    "cid,indices,error",
    [
        ("B13", (50, 52, 59), "exact_neckline.*2025-04-14.*161.72000122070312.*b55"),
        ("B23", (29, 33, 34), "stale_historical"),
    ],
)
def test_bad_anchors_rejected(db, cid, indices, error):
    c = case(cid)
    snapshot.capture(db, c["symbol"], c["window"])
    ev = snapshot.read(db, snapshot.freeze(db, c["symbol"])["id"])

    def components(ix):
        return [
            dict(
                label=k,
                bar_ref=ev["bars"][i]["bar_ref"],
                price=ev["bars"][i][
                    "high_price" if k == "neckline_high" else "low_price"
                ],
            )
            for k, i in zip(("first_low", "neckline_high", "second_low"), ix)
        ]

    raw = dict(
        schema_version="1.0",
        trend_context=dict(regime="range", summary="", evidence_refs=[]),
        references=[],
        pattern=dict(
            name="double_bottom",
            structure_status="candidate",
            components=components(indices),
            supporting_reasons=[],
            counter_reasons=[],
            key_level_behavior="",
            rule_version_ids=[],
            data_gaps=[],
        ),
    )
    with pytest.raises(ValueError, match=error):
        validator.validate("stage1", raw, ev, [])
    if cid == "B13":
        raw["pattern"]["components"] = components((50, 55, 59))
        assert validator.validate("stage1", raw, ev, []) == raw
        raw["pattern"]["components"][1]["price"] = str(Decimal("161.72"))
        with pytest.raises(ValueError, match="exact_neckline"):
            validator.validate("stage1", raw, ev, [])


def test_structure_budget_guard(db):
    import sqlite3
    from app.config import MODELS
    from app.harness import budget
    from evals.rag_structure_eval import CAP, RID

    c = apple()[0]
    base.setup(db, [c], {}, rid=RID, cap=CAP)
    assert budget.balance(db)["eval"]["remaining_micro_usd"] == 150_000
    jid = base.create_job(db, c, "E", rid=RID)
    base.jobs.transition(db, jid, "stage1")

    def reserve(purpose):
        return budget.reserve(
            db,
            MODELS["deepseek"],
            100,
            1800,
            ledger_type="eval",
            purpose=purpose,
            job_id=jid,
            eval_run_id=RID,
        )

    with pytest.raises(sqlite3.IntegrityError):
        reserve("review_stage2a")
    cid = reserve("review_stage1")
    db.execute(
        "UPDATE llm_calls SET billing_month='2020-01',status='settled',actual_micro_usd=? WHERE call_id=?",
        (CAP - 5000, cid),
    )
    with pytest.raises(sqlite3.IntegrityError):
        reserve("repair_retry")
