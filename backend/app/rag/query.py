"""Market-only features. The caller supplies the initial, as-of snapshot."""

from decimal import Decimal
from statistics import median

FEATURE_VERSION = "v2"


def pct(value, base):
    return round(float((value - base) * 100 / base), 3) if base else None


def extract_features(evidence):
    if set(evidence) != {"bars", "swings"}:
        raise ValueError("only frozen bars and swings allowed")
    bars = sorted(
        (b for b in evidence["bars"] if b["timeframe"] == "D"),
        key=lambda b: b["trade_date"],
    )[-60:]
    if not bars:
        raise ValueError("no daily observations")
    highs, lows, closes = (
        [Decimal(str(b[field])) for b in bars]
        for field in ("high_price", "low_price", "close_price")
    )
    positions = {b["bar_ref"]: i for i, b in enumerate(bars)}

    def pivots(kind):
        return sorted(
            {
                positions[s["bar_ref"]]
                for s in evidence["swings"]
                if s["kind"] == kind
                and s["status"] == "confirmed"
                and s["bar_ref"] in positions
            }
        )

    def steps(indices, prices):
        return sum(prices[b] < prices[a] for a, b in zip(indices, indices[1:]))

    li, hi = pivots("low"), pivots("high")
    gap = rebound = peak = crest = None
    if len(li) >= 2:
        a, b = li[-2:]
        gap = pct(lows[b], lows[a])
        if b > a + 1:
            crest = max(highs[a + 1 : b])
            rebound = pct(crest, lows[a])
        if b + 1 < len(bars):
            peak = float(max(highs[b + 1 :]))
    span = highs[-1] - lows[-1]
    opening = Decimal(str(bars[-1]["open_price"]))
    # Fraction of adjacent pairs intersecting in the last ten sessions.
    pairs = range(max(1, len(bars) - 9), len(bars))
    overlap = sum(max(lows[i - 1 : i + 1]) <= min(highs[i - 1 : i + 1]) for i in pairs)
    ranges = [
        (high - low) * 100 / close
        for high, low, close in zip(highs, lows, closes)
        if close
    ]
    volumes = [b.get("volume") for b in bars[-21:-1] if b.get("volume") is not None]
    volume = bars[-1].get("volume")
    median_volume = median(volumes) if volume is not None and volumes else None
    return dict(
        feature_version=FEATURE_VERSION,
        daily_count=len(bars),
        return_20d_pct=pct(closes[-1], closes[-21]) if len(bars) > 20 else None,
        return_5d_pct=pct(closes[-1], closes[-6]) if len(bars) > 5 else None,
        swing_low_count=len(li),
        swing_high_count=len(hi),
        recent_low_gap_pct=gap,
        troughs=[float(lows[i]) for i in li[-3:]],
        crest=float(crest) if crest is not None else None,
        falling_crests=len(li) >= 3
        and all(j > i + 1 for i, j in zip(li[-3:-1], li[-2:]))
        and max(highs[li[-3] + 1 : li[-2]]) > max(highs[li[-2] + 1 : li[-1]]),
        low_vs_pivot_pct=pct(lows[-1], lows[li[-1]]) if li else None,
        gap_below=len(bars) > 1 and opening < lows[-2],
        latest_close=float(closes[-1]),
        intervening_rebound_pct=rebound,
        peak_after_second_low=peak,
        lower_low_steps=steps(li, lows),
        lower_high_steps=steps(hi, highs),
        overlap_ratio_10d=round(overlap / len(pairs), 4) if pairs else None,
        median_range_pct=round(float(median(ranges)), 3) if ranges else None,
        latest_close_vs_prior_low_pct=pct(closes[-1], lows[li[-1]]) if li else None,
        latest_bar_final=bars[-1].get("bar_status") == "final",
        latest_bar_bullish=closes[-1] > opening,
        latest_lower_wick_ratio=round(
            float((min(opening, closes[-1]) - lows[-1]) / span), 4
        )
        if span
        else None,
        latest_close_above_prior_high=closes[-1] > highs[-2] if len(bars) > 1 else None,
        latest_volume_ratio=round(volume / median_volume, 3) if median_volume else None,
    )


def build_query_v1(features):
    f = features
    sentences = []
    price = "settlement" if f["latest_bar_final"] else "observed price"
    if not f["latest_bar_final"]:
        sentences.append("The last daily bar is not final.")
    for days in (20, 5):
        change = f[f"return_{days}d_pct"]
        if change is not None:
            sentences.append(
                f"Over {days} sessions the price changed by {change:+.2f}%."
            )
    sentences.append(
        f"Across {f['daily_count']:d} daily bars, {f['swing_low_count']:d} confirmed troughs "
        f"and {f['swing_high_count']:d} peaks include {f['lower_low_steps']:d} lower lows "
        f"and {f['lower_high_steps']:d} lower highs."
    )
    for key, template in (
        (
            "recent_low_gap_pct",
            "The latest trough differed from the previous one by {:+.2f}%.",
        ),
        (
            "intervening_rebound_pct",
            "The intervening crest rose {:.2f}% from the earlier low.",
        ),
        (
            "peak_after_second_low",
            "The highest trade after the later trough was {:.2f}.",
        ),
        (
            "overlap_ratio_10d",
            "Adjacent daily ranges overlap in {:.0%} of recent pairs.",
        ),
        ("median_range_pct", "Median daily range was {:.2f}% of closing price."),
        (
            "latest_close_vs_prior_low_pct",
            "Latest " + price + " was {:+.2f}% relative to the last confirmed low.",
        ),
        ("latest_lower_wick_ratio", "The lower wick covered {:.0%} of the daily span."),
        ("latest_volume_ratio", "Volume was {:.2f} times the preceding median."),
    ):
        if f[key] is not None:
            sentences.append(template.format(f[key]))
    sentences.append(
        "Price was above the open."
        if f["latest_bar_bullish"]
        else "Price was at or below the open."
    )
    if f["latest_close_above_prior_high"] is not None:
        sentences.append(
            f"The {price} exceeded the prior high."
            if f["latest_close_above_prior_high"]
            else f"The {price} did not exceed the prior high."
        )
    return " ".join(sentences)


def build_query(features):
    """Prefer local geometry and the latest test over a checklist of indicators."""
    f = features
    scale = f["median_range_pct"] or 1
    move = f["return_20d_pct"]
    recent = f["return_5d_pct"]
    overlap = f["overlap_ratio_10d"]
    if recent is not None and recent < -2 * scale:
        context = f"Rapid selling cut prices by {-recent:.1f}% in five sessions."
    elif move is not None and move <= -2 * scale:
        context = f"The 20-session decline reached {-move:.1f}% against a typical daily span of {scale:.1f}%."
    elif move is not None and move >= 2 * scale:
        context = f"Prices advanced {move:.1f}% over twenty sessions."
    elif overlap is not None and overlap >= 0.75:
        context = f"Recent trading showed {overlap:.0%} adjacent range overlap."
    elif recent is not None:
        context = f"Five-session change was {recent:+.1f}%."
    else:
        context = f"The window contains {f['daily_count']:d} daily bars."
    sentences = [context]
    troughs = f["troughs"]
    low_gap = f["low_vs_pivot_pct"]
    testing = low_gap is not None and abs(low_gap) < scale
    if testing and abs(f["recent_low_gap_pct"] or 0) > scale:
        sentences.append(
            f"Price returned to the vicinity of an earlier swing low at {troughs[-1]:g}."
        )
    elif len(troughs) == 3 and troughs[0] > troughs[1] > troughs[2]:
        a, b, c = troughs
        if b - c < 0.8 * (a - b):
            sentences.append(
                f"Successive lows at {a:g}, {b:g} and {c:g} made progressively smaller downside extensions."
            )
        elif b - c > 1.2 * (a - b):
            sentences.append(
                f"Downward swings from {a:g} through {b:g} to {c:g} widened on the last leg."
            )
        else:
            sentences.append(
                f"Troughs at {a:g}, {b:g} and {c:g} descended in roughly equal price steps."
            )
        if f["falling_crests"]:
            sentences.append(
                "The two intervening rallies also peaked at descending prices."
            )
    elif len(troughs) >= 2:
        a, b = troughs[-2:]
        gap = f["recent_low_gap_pct"]
        if abs(gap) <= scale / 2:
            sentences.append(
                f"Two lows at {a:g} and {b:g} were within half a typical daily range in percentage terms."
            )
        elif gap > 0:
            sentences.append(
                f"The second trough stood {gap:.1f}% higher than the first ({a:g} then {b:g})."
            )
        else:
            sentences.append(
                f"A later low at {b:g} undercut the previous trough of {a:g} by {-gap:.1f}%."
            )
    else:
        sentences.append(f"Only {len(troughs)} confirmed lows are visible.")
    crest, peak = f["crest"], f["peak_after_second_low"]
    if (
        len(sentences) < 3
        and abs(f["recent_low_gap_pct"] or 0) <= 2 * scale
        and crest is not None
        and peak is not None
    ):
        relation = "above" if peak > crest else "at or below"
        sentences.append(
            f"The peak after the second low was {peak:g}, {relation} the intervening crest of {crest:g}."
        )
    price = f["latest_close"]
    if not f["latest_bar_final"]:
        sentences.append(f"The last daily bar is not final and trades at {price:g}.")
    elif low_gap is not None and low_gap < -scale and price < troughs[-1]:
        sentences.append(
            f"Selling broke through the old floor at {troughs[-1]:g} and closed below it at {price:g}."
        )
    elif low_gap is not None and low_gap <= 0:
        action = "reclaimed" if price > troughs[-1] else "closed at or below"
        sentences.append(
            f"After testing the previous low, price {action} {troughs[-1]:g} at settlement ({price:g})."
        )
    elif low_gap is not None and low_gap < scale / 2:
        sentences.append(
            f"The latest pullback came within {low_gap:.2f}% of the prior low and closed at {price:g}."
        )
    elif f["latest_close_above_prior_high"]:
        sentences.append(
            f"Settlement at {price:g} cleared the previous session's high."
        )
    elif (f["latest_lower_wick_ratio"] or 0) >= 0.4:
        sentences.append(
            f"A lower wick occupied {f['latest_lower_wick_ratio']:.0%} of the final bar."
        )
    elif len(sentences) < 3:
        sentences.append(f"The final price was {price:g}.")
    if f["gap_below"]:
        sentences.append("The latest open gapped below the preceding daily low.")
    elif (f["latest_volume_ratio"] or 0) >= 2:
        sentences.append(
            f"Last volume reached {f['latest_volume_ratio']:.1f} times the preceding median."
        )
    return " ".join(sentences)
