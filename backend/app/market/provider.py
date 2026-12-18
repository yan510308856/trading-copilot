"""只读 Chart 数据。除权日不是公告日，事件公开时间保守取抓取时刻。"""

from datetime import datetime, time
from itertools import groupby
from zoneinfo import ZoneInfo

import httpx

from app.db.records import utc

NY = ZoneInfo("America/New_York")
SOURCE = dict(source_name="Yahoo Finance chart", source_version="v8")


def chart(symbol, interval="1d"):
    response = httpx.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol.replace('.', '-')}",
        params={"range": "2y" if interval == "1d" else "5d", "interval": interval, "events": "div,splits"},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=15,
    )
    response.raise_for_status()
    result = response.json()["chart"]["result"][0]
    if result["meta"]["symbol"] != symbol.replace(".", "-") or result["meta"]["dataGranularity"] != interval:
        raise ValueError("行情标的或周期不匹配")
    if result["meta"]["exchangeTimezoneName"] != NY.key or result["meta"]["currency"] != "USD":
        raise ValueError("仅支持美元美股")
    return result


def quotes(data):
    prices = data["indicators"]["quote"][0]
    for i, ts in enumerate(data["timestamp"]):
        values = [prices[k][i] for k in ("open", "high", "low", "close", "volume")]
        if None in values:
            continue
        yield (
            datetime.fromtimestamp(ts, NY),
            dict(
                open_price=values[0],
                high_price=values[1],
                low_price=values[2],
                close_price=values[3],
                volume=values[4],
            ),
        )


def aggregate(items):
    return items[-1] | dict(
        open_price=items[0]["open_price"],
        high_price=max(x["high_price"] for x in items),
        low_price=min(x["low_price"] for x in items),
        volume=sum(x["volume"] for x in items),
    )


def weekly(bars, now=None):
    now = now or datetime.now(NY)
    result = []
    for _, group in groupby(bars, key=lambda b: datetime.fromisoformat(b["trade_date"]).isocalendar()[:2]):
        result.append(aggregate(list(group)) | {"timeframe": "W"})
    if result:
        last = datetime.fromisoformat(result[-1]["trade_date"]).date()
        if last.isocalendar()[:2] == now.date().isocalendar()[:2] and last.weekday() < 4:
            result[-1]["bar_status"] = "forming"
    return result


def daily(data, limit, now):
    # Chart 历史 OHLC 可能已按之后的拆股调整，禁止把跨拆股片段当原始价。
    split = max((x["date"] for x in data.get("events", {}).get("splits", {}).values()), default=0)
    bars = []
    for at, values in quotes(data):
        if at.timestamp() < split or at > now:
            continue
        close = datetime.combine(at.date(), time(16), NY)
        state = "final" if at.date() < now.date() else "forming" if now < close else "closed_pending_final"
        bars.append(
            values
            | SOURCE
            | dict(
                timeframe="D",
                trade_date=at.date().isoformat(),
                bar_status=state,
                observed_at=utc(close if state == "final" else now),
            )
        )
    if not bars:
        raise ValueError("行情为空")
    return bars[-limit:]


def fetch(symbol, limit):
    data = chart(symbol)
    now = datetime.now(NY)
    bars = daily(data, limit, now)
    for b in bars:
        b["observed_at"] = utc(now)
    events = []
    for key, kind in [("dividends", "dividend"), ("splits", "split")]:
        for entry in data.get("events", {}).get(key, {}).values():
            day = datetime.fromtimestamp(entry["date"], NY).date().isoformat()
            if day >= bars[0]["trade_date"]:
                events.append(
                    SOURCE
                    | dict(
                        event_type=kind,
                        title=f"{symbol} {kind}",
                        event_date=day,
                        summary=str(entry.get("amount", entry.get("splitRatio"))),
                        published_at=utc(now),
                        uncertainty_note="首次观察时已公开，原公告时刻未知。来源仅覆盖分红、拆股。",
                    )
                )
    return bars + weekly(bars, now), events
