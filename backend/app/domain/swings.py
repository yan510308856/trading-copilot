from decimal import Decimal

from app.config import LIMITS


def swings(bars, window=None):
    """输入为截止时点已过滤、按交易日升序排列的单一周期序列。"""
    width = LIMITS["swing_window"] if window is None else window
    if width < 1:
        raise ValueError("拐点窗口必须为正")
    result = []
    previous = None
    for i in range(width, len(bars)):
        bar = bars[i]
        left, right = bars[i - width : i], bars[i + 1 : i + 1 + width]
        confirmed = len(right) == width and all(b["bar_status"] == "final" for b in [*left, bar, *right])
        for kind, extreme in (("high", max), ("low", min)):
            key = kind + "_price"
            price = Decimal(bar[key])
            other = extreme(Decimal(b[key]) for b in left + right)
            if price == other or extreme(price, other) != price:
                continue
            result.append(
                dict(
                    kind=kind,
                    bar_ref=bar["bar_ref"],
                    record_id=bar["id"],
                    trade_date=bar["trade_date"],
                    price=str(price),
                    status="confirmed" if confirmed else "candidate",
                    change_pct=str(((price - previous) * 100 / previous).quantize(Decimal("0.01")))
                    if previous
                    else None,
                )
            )
            previous = price
    return result
