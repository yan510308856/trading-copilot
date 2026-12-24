"""Deterministic daily observations, never a trade decision or an entry trigger."""

from decimal import Decimal as D

from app.domain.swings import swings as detect


BAR_FIELDS = frozenset(
    "id bar_ref symbol timeframe trade_date bar_status price_basis adjustment_factor "
    "open_price high_price low_price close_price volume source_name source_version "
    "observed_at first_seen_at source_tz time_verified".split()
)
SWING_FIELDS = frozenset(
    "kind bar_ref record_id trade_date price status change_pct".split()
)


def value(bar, field):
    return D(str(bar[field + "_price"]))


def pct(price, base):
    return float(((price / base - 1) * 100).quantize(D("0.01")))


def peak_between(bars, start, end):
    """Strictly interior, earliest tie. No inferred order within a session."""
    return max(
        (b for b in bars if b["timeframe"] == "D" and start < b["trade_date"] < end),
        key=lambda b: value(b, "high"),
        default=None,
    )


def recency(bars, i):
    peak = max(bars[i + 1 :], key=lambda b: value(b, "high"), default=None)
    age = len(bars) - 1 - i
    gain = drawdown = None
    stale = age > 15
    if peak:
        high = value(peak, "high")
        low = value(bars[i], "low")
        close = value(bars[-1], "close")
        gain = pct(high, low)
        drawdown = -pct(close, high)
        stale |= (
            high > value(bars[-1], "high")
            and high >= low * D("1.12")
            and close <= high * D("0.93")
        )
    return peak, dict(
        recency_status="stale_historical" if stale else "recent",
        max_gain_since_second_low_pct=gain,
        drawdown_from_post_peak_pct=drawdown,
    )


def signal(bars):
    b = bars[-1]
    op, high, low, close = (value(b, k) for k in ("open", "high", "low", "close"))
    width = high - low
    body, wick, pos = (
        x / width if width else D(0)
        for x in (abs(close - op), min(op, close) - low, close - low)
    )
    final = b["bar_status"] == "final"
    above = close > value(bars[-2], "high") if len(bars) > 1 and final else None
    strong = body >= D(".55") and pos >= D(".75") and above
    rejected = (
        wick >= D(".40")
        and pos >= D(".65")
        and len(bars) > 1
        and low <= value(bars[-2], "low")
    )
    ema = volume = None
    if len(bars) >= 20:
        ema = sum(value(x, "close") for x in bars[:20]) / 20
        for x in bars[20:]:
            ema += (value(x, "close") - ema) * 2 / 21
    if len(bars) > 20 and all(x.get("volume") is not None for x in bars[-21:]):
        total = sum(x["volume"] for x in bars[-21:-1])
        if total:
            volume = round(b["volume"] * 20 / total, 3)
    return dict(
        bar_status=b["bar_status"],
        body_direction="bullish" if close > op else "bearish" if close < op else "flat",
        body_ratio=round(float(body), 4),
        lower_wick_ratio=round(float(wick), 4),
        close_position_pct=round(float(pos * 100), 2) if width else None,
        close_above_prior_high=above,
        ema20=str(ema.quantize(D(".0001"))) if ema else None,
        ema20_deviation_pct=pct(close, ema) if ema else None,
        volume_ratio_20d=volume,
        reversal_signal_present=bool(final and close > op and (strong or rejected)),
    )


def structure_facts(*, bars, swings):
    """Require the already cutoff-filtered daily manifest, in request order."""
    if not isinstance(bars, (list, tuple)) or not isinstance(swings, (list, tuple)):
        raise ValueError("only frozen daily bars and confirmed swings allowed")
    if not bars or any(b["timeframe"] != "D" for b in bars):
        raise ValueError("frozen daily bars required")
    dates = [b["trade_date"] for b in bars]
    if (
        dates != sorted(set(dates))
        or len({b["bar_ref"].split("/")[0] for b in bars}) != 1
    ):
        raise ValueError("single ordered daily window required")
    if any(b.keys() - BAR_FIELDS for b in bars) or any(
        p.keys() - SWING_FIELDS for p in swings
    ):
        raise ValueError("non-market input")
    for b in bars:
        if not b["bar_ref"].endswith("/D/" + b["trade_date"]) or not b.get(
            "time_verified", True
        ):
            raise ValueError("unverified daily bar")

    # A pivot confirmed only by future bars cannot enter the frozen window.
    def identity(p):
        return (
            p["bar_ref"],
            p["kind"],
            p["record_id"],
            p["trade_date"],
            D(str(p["price"])),
        )

    confirmed = {identity(p) for p in detect(bars) if p["status"] == "confirmed"}
    if any(p["status"] != "confirmed" or identity(p) not in confirmed for p in swings):
        raise ValueError("only confirmed in-window swings allowed")
    positions = {b["bar_ref"]: i for i, b in enumerate(bars)}
    lows = sorted({positions[p["bar_ref"]] for p in swings if p["kind"] == "low"})
    last = bars[-1]

    def point(b, field="low"):
        if b is None:
            return None
        return dict(
            bar_ref=b["bar_ref"],
            trade_date=b["trade_date"],
            price=str(b[field + "_price"]),
            record_id="b" + str(positions[b["bar_ref"]]),
        )

    def between(i, j):
        return peak_between(bars, dates[i], dates[j])

    def pair(i, j):
        peak, status = recency(bars, j)
        return dict(
            first_low=point(bars[i]),
            second_low=point(bars[j]),
            low_gap_pct=pct(value(bars[j], "low"), value(bars[i], "low")),
            exact_neckline=point(between(i, j), "high"),
            post_second_low_peak=point(peak, "high"),
            bars_since_second_low=len(bars) - 1 - j,
            **status,
        )

    facts = dict(
        double_bottom_candidate=None,
        three_push_wedge_candidate=None,
        support_retest_candidate=None,
        latest_signal_bar=point(last, "close") | signal(bars),
    )
    if len(lows) >= 2:
        facts["double_bottom_candidate"] = pair(*lows[-2:])
        # Keep a nearby older pair as historical context only, not another positive candidate.
        for i, j in reversed(list(zip(lows, lows[1:-1]))):
            if abs(value(bars[j], "low") / value(bars[i], "low") - 1) <= D(".035"):
                older = pair(i, j)
                if older["recency_status"] == "stale_historical":
                    facts["prior_stale_pair"] = older
                    break
    if lows:
        # Last bar is not a confirmed swing. Record the interval without promoting it.
        facts["latest_bar_interval"] = dict(
            from_low=point(bars[lows[-1]]),
            latest_low=point(last),
            exact_neckline=point(between(lows[-1], len(bars) - 1), "high"),
        )
    for k in range(len(lows) - 1, 1, -1):
        i, j, m = lows[k - 2 : k + 1]
        a, b, c = (value(bars[t], "low") for t in (i, j, m))
        if not a > b > c:
            continue
        x, y = between(i, j), between(j, m)
        if not all(
            h and value(h, "high") > max(value(bars[u], "high"), value(bars[v], "high"))
            for h, u, v in ((x, i, j), (y, j, m))
        ):
            continue
        facts["three_push_wedge_candidate"] = dict(
            push_1=point(bars[i]),
            bounce_1=point(x, "high"),
            push_2=point(bars[j]),
            bounce_2=point(y, "high"),
            push_3=point(bars[m]),
            lower_extensions=[str(a - b), str(b - c)],
            extensions_narrowing=b - c < a - b,
            bars_since_push_3=len(bars) - 1 - m,
            recency_status=recency(bars, m)[1]["recency_status"],
        )
        break
    for i in reversed(lows):
        level = value(bars[i], "low")
        low, close = value(last, "low"), value(last, "close")
        if low > level * D("1.015") or any(
            value(b, "close") < level for b in bars[i + 1 : -1]
        ):
            continue
        status = "approaching"
        if low <= level:
            if last["bar_status"] != "final":
                status = None  # no closing judgment on provisional prices
            elif close < level:
                status = "closed_below_broken"
            else:
                status = "intraday_touch_reclaimed"
        facts["support_retest_candidate"] = dict(
            support_level=point(bars[i]),
            support_touch=point(last),
            low_distance_pct=pct(low, level),
            close_distance_pct=pct(close, level),
            touch_status=status,
        )
        break
    return facts
