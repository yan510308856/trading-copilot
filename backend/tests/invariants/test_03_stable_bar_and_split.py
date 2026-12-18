from concurrent.futures import ThreadPoolExecutor

import pytest
from app.db.connection import connect
from app.market.snapshot import capture, expand, freeze, read


def test_stable_refs_and_frozen_split(db, path, bar):
    capture(db, "AAPL", [bar(i) for i in range(250)] + [bar(245, timeframe="W")])
    manifest = freeze(db, "AAPL")["id"]
    initial = read(db, manifest)
    assert len(initial["bars"]) == 60
    with ThreadPoolExecutor(2) as pool:

        def extend(step):
            with connect(path) as conn:
                expand(conn, manifest, step, 250)

        list(pool.map(extend, ["expand_lookback_window", "fetch_higher_timeframe"]))
    expanded = read(db, manifest)
    daily = [b for b in expanded["bars"] if b["timeframe"] == "D"]
    assert len(daily) == 250 and len(expanded["bars"]) == 251
    assert daily[-60:] == initial["bars"]
    assert len({b["bar_ref"] for b in daily}) == 250
    assert read(db, manifest, initial_only=True) == initial
    capture(
        db,
        "AAPL",
        [
            bar(
                249,
                price_basis="adjusted_as_of",
                adjustment_factor="0.5",
                open_price="5",
                high_price="6",
                low_price="4",
                close_price="5.5",
                source_version="split",
            ),
            bar(249, close_price="10.2", source_version="corrected"),
        ],
    )
    adjusted = freeze(db, "AAPL", basis="adjusted_as_of")
    assert read(db, adjusted["id"])["bars"][0]["adjustment_factor"] == "0.5"
    assert read(db, freeze(db, "AAPL")["id"])["bars"][-1]["close_price"] == "10.2"
    assert read(db, manifest) == expanded
    with pytest.raises(ValueError):
        expand(db, manifest, "expand_lookback_window", 251)


def test_later_final_does_not_rewrite_forming_bar(db, bar):
    capture(db, "AAPL", [bar(bar_status="forming")])
    mid = freeze(db, "AAPL")["id"]
    before = read(db, mid)
    capture(db, "AAPL", [bar(bar_status="final", close_price="11.5")])
    assert read(db, mid) == before
    assert read(db, freeze(db, "AAPL")["id"])["bars"][0]["bar_status"] == "final"
