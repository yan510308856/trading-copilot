from datetime import datetime

from app.market.provider import NY, daily, weekly


def test_chart_split_and_pending_close():
    at = [datetime(2026, 12, d, 9, 30, tzinfo=NY).timestamp() for d in (7, 8, 9)]
    data = {
        "timestamp": at,
        "events": {"splits": {"s": {"date": at[1]}}},
        "indicators": {
            "quote": [
                dict(
                    open=[90, 45, 46],
                    high=[94, 47, 48],
                    low=[88, 44, 45],
                    close=[92, 46, 47],
                    volume=[10, 20, 30],
                )
            ]
        },
    }
    bars = daily(data, 250, datetime(2026, 12, 9, 12, tzinfo=NY))
    assert [b["bar_status"] for b in bars] == ["final", "forming"]
    assert weekly(bars)[0]["volume"] == 50
    assert daily(data, 250, datetime(2026, 12, 9, 17, tzinfo=NY))[-1]["bar_status"] == "closed_pending_final"
    assert daily(data, 250, datetime(2026, 12, 10, 12, tzinfo=NY))[-1]["bar_status"] == "final"


def test_historical_thursday_remains_final(bar):
    bars = [bar(3)]
    assert bars[0]["trade_date"] == "2024-01-04"
    assert weekly(bars, datetime(2024, 1, 4, 17, tzinfo=NY))[0]["bar_status"] == "forming"
    assert weekly(bars, datetime(2025, 1, 2, 17, tzinfo=NY))[0]["bar_status"] == "final"


def test_invalid_market_response_and_missing_quotes(monkeypatch):
    import httpx
    import pytest
    from app.market import provider

    meta = dict(symbol="WRONG", dataGranularity="1d", exchangeTimezoneName=NY.key, currency="USD")
    date = datetime(2024, 1, 2, 10, tzinfo=NY).timestamp()
    prices = dict(open=[10], high=[12], low=[8], close=[11], volume=[None])
    result = dict(meta=meta, timestamp=[date], indicators={"quote": [prices]})

    def respond(url, **kwargs):
        assert url.endswith("/BRK-B")
        return httpx.Response(200, json={"chart": {"result": [result]}}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", respond)
    with pytest.raises(ValueError, match="标的或周期"):
        provider.fetch("BRK.B", 60)
    meta.update(symbol="BRK-B", currency="EUR")
    with pytest.raises(ValueError, match="美元"):
        provider.fetch("BRK.B", 60)
    meta["currency"] = "USD"
    with pytest.raises(ValueError, match="行情为空"):
        provider.fetch("BRK.B", 60)
    prices["volume"] = [100]
    result["events"] = {"dividends": {"1": {"date": date, "amount": 1}}}
    bars, events = provider.fetch("BRK.B", 60)
    assert [b["timeframe"] for b in bars] == ["D", "W"]
    assert events[0]["event_type"] == "dividend"
