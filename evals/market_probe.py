"""M0 一次性只读采样。只验证时间来源，不向正式行情库写入未核实数据。"""
import hashlib
import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx

URL = "https://query1.finance.yahoo.com/v8/finance/chart/AAPL?range=5d&interval=1d"


def utc_text(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def inspect_bar(result, received):
    meta = result["meta"]
    tz = ZoneInfo(meta["exchangeTimezoneName"])
    start = datetime.fromtimestamp(result["timestamp"][-1], UTC)
    quote_time = datetime.fromtimestamp(meta["regularMarketTime"], UTC)
    day = start.astimezone(tz).date()
    if (meta["dataGranularity"] != "1d" or meta["symbol"] != "AAPL"
            or day != quote_time.astimezone(tz).date() or not start <= quote_time <= received):
        raise ValueError("日线与最新常规交易时间不匹配")
    quote = result["indicators"]["quote"][0]
    values = [quote[k][-1] for k in ("open", "high", "low", "close", "volume")]
    if None in values:
        raise ValueError("OHLCV 不完整")
    # regularMarketTime 只证明标的最近行情时间，无法证明整根日线何时定稿。
    # 以本次实际观察为保守上界，不把开盘时间回填为整根 K 线可见时间。
    return {
        "bar_ref": f"AAPL/D/{day}", "source_tz": tz.key,
        "source_version": hashlib.sha256(json.dumps([day.isoformat(), values]).encode()).hexdigest(),
        "bucket_start": utc_text(start), "regularMarketTime": utc_text(quote_time),
        "observed_at": utc_text(received), "first_seen_at": utc_text(received),
        "time_verified": 0,
    }


if __name__ == "__main__":
    response = httpx.get(URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    received = datetime.now(UTC)
    result = response.raise_for_status().json()["chart"]["result"][0]
    print(json.dumps(inspect_bar(result, received), indent=2))
