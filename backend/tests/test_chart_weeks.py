from app.services.job_runner import chart_weeks


def test_chart_weeks_keeps_manifest_and_uses_numeric_prices():
    bar = dict(
        id="one",
        bar_ref="AAPL/D/2026-12-14",
        timeframe="D",
        trade_date="2026-12-14",
        open_price="95",
        high_price="99",
        low_price="90",
        close_price="97",
        volume=20,
        bar_status="final",
    )
    second = bar | dict(
        id="two", bar_ref="AAPL/D/2026-12-15", trade_date="2026-12-15", high_price="101", close_price="100"
    )
    evidence = {"bars": [bar.copy(), second.copy()]}
    chart_weeks(evidence, "2026-12-15T22:00:00+00:00")
    assert evidence["bars"] == [bar, second]
    assert evidence["derived_weeks"] == [
        dict(
            trade_date="2026-12-15",
            open_price="95",
            high_price="101",
            low_price="90",
            close_price="100",
            volume=40,
            bar_status="forming",
        )
    ]
    frozen = {"bars": [bar, second | {"timeframe": "W", "bar_ref": "AAPL/W/2026-12-15"}]}
    chart_weeks(frozen, "2026-12-15T22:00:00+00:00")
    assert "derived_weeks" not in frozen
