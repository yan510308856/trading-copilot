import pytest
from app.domain.swings import swings
from app.market.snapshot import capture, freeze, read


def test_candidate_requires_final_right_bars(db, bar):
    bars = [bar(i, low_price=str(price)) for i, price in enumerate([8, 7, 5, 6, 8])]
    capture(db, "AAPL", bars[:3])
    first = freeze(db, "AAPL")
    (point,) = read(db, first["id"])["swings"]
    assert point["status"] == "candidate"
    for status in ("forming", "closed_pending_final", "final"):
        capture(db, "AAPL", [bars[3], bars[4] | dict(bar_status=status, source_version=status)])
        result = read(db, freeze(db, "AAPL")["id"])
        (low,) = result["swings"]
        assert low["status"] == ("confirmed" if status == "final" else "candidate")
        assert low["bar_ref"] == point["bar_ref"]
    assert read(db, first["id"])["swings"] == [point]
    with pytest.raises(ValueError):
        capture(db, "AAPL", [bar(10, price_basis="adjusted_as_of")])


def test_one_sided_high_and_equal_extremes():
    bars = [
        dict(
            high_price=str(v),
            low_price="1",
            id=str(i),
            bar_ref=str(i),
            trade_date="2024-01-01",
            bar_status="final",
        )
        for i, v in enumerate([2, 3, 5, 4, 3])
    ]
    assert swings(bars)[0]["kind"] == "high"
    bars[3]["high_price"] = "5"
    assert swings(bars) == []


def test_swing_change_has_two_decimal_places():
    bars = [
        dict(
            high_price=str(high),
            low_price=str(low),
            id=str(i),
            bar_ref=str(i),
            trade_date="2024-01-01",
            bar_status="final",
        )
        for i, (high, low) in enumerate([(5, 4), (6, 5), (5, 2), (7, 4), (6, 3)])
    ]
    assert [p["change_pct"] for p in swings(bars, window=1)] == [None, "-66.67", "250.00", "-57.14"]
