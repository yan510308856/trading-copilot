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
