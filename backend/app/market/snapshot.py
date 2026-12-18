import json
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.config import LIMITS
from app.db.connection import immediate, snapshot_read
from app.db.records import dump, insert, one, rows, uid, utc
from app.domain.swings import swings

PRICE_FIELDS = ("open_price", "high_price", "low_price", "close_price")


def capture(db, symbol, bars, events=()):
    """数据源调用在事务外完成。相同来源版本重复到达时保留首次取得时间。"""
    prepared = []
    for item in bars:
        b = dict(item)
        day = date.fromisoformat(b["trade_date"]).isoformat()
        tz = ZoneInfo(b.get("source_tz", "America/New_York"))
        if not b.get("observed_at") or b.get("symbol", symbol) != symbol:
            raise ValueError("缺少观察时间或行情标的不匹配")
        observed = utc(b["observed_at"])
        if day > datetime.fromisoformat(observed).astimezone(tz).date().isoformat():
            raise ValueError("交易日晚于观察时间")
        basis = b.get("price_basis", "raw")
        factor = b.get("adjustment_factor")
        if (basis == "adjusted_as_of") != (factor is not None):
            raise ValueError("复权序列必须保存当时的因子，原始价不附因子")
        for key in PRICE_FIELDS:
            value = Decimal(str(b[key]))
            if not value.is_finite() or value <= 0:
                raise ValueError("无效行情价格")
            b[key] = str(value)
        opening, high, low, close = (Decimal(b[key]) for key in PRICE_FIELDS)
        if not (low <= min(opening, close) <= max(opening, close) <= high):
            raise ValueError("OHLC 价格范围无效")
        if type(b["volume"]) is not int or b["volume"] < 0:
            raise ValueError("无效成交量")
        if factor is not None and (not Decimal(str(factor)).is_finite() or Decimal(str(factor)) <= 0):
            raise ValueError("无效复权因子")
        ref = f"{symbol}/{b['timeframe']}/{day}"
        prepared.append(
            dict(
                id=uid("bar"),
                symbol=symbol,
                bar_ref=ref,
                trade_date=day,
                observed_at=observed,
                source_tz=tz.key,
                price_basis=basis,
                adjustment_factor=str(factor) if factor is not None else None,
                time_verified=b.get("time_verified", 1),
                **{
                    k: b[k]
                    for k in (
                        *PRICE_FIELDS,
                        "timeframe",
                        "bar_status",
                        "volume",
                        "source_name",
                        "source_version",
                    )
                },
            )
        )
    with immediate(db):
        stamp = utc()
        for b in prepared:
            if not db.execute(
                """SELECT 1 FROM market_bars WHERE bar_ref=:bar_ref AND price_basis=:price_basis
                AND source_name=:source_name AND source_version=:source_version
                AND observed_at=:observed_at AND bar_status=:bar_status AND time_verified=:time_verified
                AND open_price=:open_price AND low_price=:low_price AND high_price=:high_price
                AND close_price=:close_price AND volume=:volume AND adjustment_factor IS :adjustment_factor""",
                b,
            ).fetchone():
                insert(db, "market_bars", b | {"first_seen_at": stamp})
        for event in events:
            if not event.get("published_at") or event.get("symbol", symbol) != symbol:
                raise ValueError("缺少公开时间或事件标的不匹配")
            data = {k: event[k] for k in ("event_type", "title", "summary", "source_name", "source_version")}
            data.update(
                id=uid("event"),
                symbol=symbol,
                first_seen_at=stamp,
                published_at=utc(event["published_at"]),
                event_date=event.get("event_date"),
                uncertainty_note=event.get("uncertainty_note"),
                time_verified=event.get("time_verified", 1),
            )
            if not db.execute(
                """SELECT 1 FROM market_events WHERE symbol=:symbol AND source_name=:source_name
                AND source_version=:source_version AND event_type=:event_type AND title=:title
                AND published_at=:published_at AND summary=:summary AND event_date IS :event_date
                AND uncertainty_note IS :uncertainty_note AND time_verified=:time_verified""",
                data,
            ).fetchone():
                insert(db, "market_events", data)
    return stamp


def _bars(db, manifest, timeframe, limit, basis):
    return rows(
        db,
        """WITH eligible AS (
        SELECT id, row_number() OVER (PARTITION BY bar_ref ORDER BY observed_at DESC,
            first_seen_at DESC,id DESC) AS rn FROM market_bars
        WHERE symbol=:symbol AND timeframe=:frame AND price_basis=:basis AND time_verified=1
          AND observed_at<=:cutoff_ts AND first_seen_at<=:seen)
        SELECT b.* FROM eligible e JOIN market_bars b ON b.id=e.id
        WHERE rn=1 ORDER BY trade_date DESC LIMIT :n""",
        manifest | dict(frame=timeframe, basis=basis, n=limit, seen=_seen_limit(manifest)),
    )[::-1]


def _seen_limit(manifest):
    if manifest["provenance_mode"] == "historical_simulation":
        return manifest["created_at"]
    return manifest["cutoff_ts"]


def _append(db, manifest_id, records, step, kind="bar"):
    db.executemany(
        """INSERT INTO evidence_manifest_items VALUES (?,?,?,?,?,?)
        ON CONFLICT(manifest_id,item_kind,item_ref) DO NOTHING""",
        [(manifest_id, kind, r.get("bar_ref", r["id"]), r["id"], step, utc()) for r in records],
    )


def freeze(db, symbol, *, mode="live", cutoff=None, basis="raw"):
    with immediate(db):
        return _freeze(db, symbol, mode, cutoff, basis)


def _freeze(db, symbol, mode, cutoff, basis):
    if mode not in ("live", "historical_eval") or basis not in ("raw", "adjusted_as_of"):
        raise ValueError("回放必须读取原清单")
    if mode == "historical_eval" and not cutoff:
        raise ValueError("历史模拟必须提供截止时间")
    stamp = utc()
    t = utc(cutoff) if cutoff else stamp
    if t > stamp:
        raise ValueError("不能使用未来截止时间")
    simulated = mode == "historical_eval"
    manifest = dict(
        id=uid("manifest"),
        symbol=symbol,
        cutoff_ts=t,
        created_at=stamp,
        provenance_mode="historical_simulation" if simulated else "live_captured",
        provenance_limitations="历史补录，仅验证观察或公开时间，不能证明当时已取得" if simulated else None,
        price_basis_plan="raw",
        price_basis_pattern=basis,
    )
    bars = _bars(db, manifest, "D", LIMITS["initial_daily_bars"], basis)
    if not bars:
        raise ValueError("缺少可验证的日线")
    points = swings(bars)
    manifest.update(
        swings_snapshot_json=dump(points),
        key_levels_snapshot_json=dump(
            [{k: p[k] for k in ("bar_ref", "price", "kind", "status")} for p in points]
        ),
    )
    insert(db, "evidence_manifests", manifest)
    _append(db, manifest["id"], bars, "initial")
    return manifest


def expand(db, manifest_id, step, target_bars=None):
    with immediate(db):
        m = one(db, "SELECT * FROM evidence_manifests WHERE id=?", (manifest_id,))
        if step == "check_event_risk":
            events = rows(
                db,
                """SELECT * FROM market_events WHERE symbol=:symbol AND time_verified=1
                AND published_at<=:cutoff_ts AND first_seen_at<=:seen ORDER BY published_at,id""",
                m | {"seen": _seen_limit(m)},
            )
            _append(db, manifest_id, events, step, "event")
        elif step in ("fetch_higher_timeframe", "expand_lookback_window"):
            weekly = step == "fetch_higher_timeframe"
            maximum = LIMITS["max_daily_bars"]
            size = maximum if target_bars is None else target_bars
            if not 1 <= size <= maximum:
                raise ValueError("窗口超限")
            bars = _bars(db, m, "W" if weekly else "D", size, m["price_basis_pattern"])
            if weekly:
                first = _bars(db, m, "D", maximum, m["price_basis_pattern"])[0]["trade_date"]
                bars = [b for b in bars if b["trade_date"] >= first]
            _append(db, manifest_id, bars, step)
        else:
            raise ValueError("未知扩窗操作")


def read(db, manifest_id, *, mode="replay", initial_only=False):
    with snapshot_read(db):
        return _read(db, manifest_id, mode, initial_only)


def _read(db, manifest_id, mode, initial_only):
    m = one(db, "SELECT * FROM evidence_manifests WHERE id=?", (manifest_id,))
    if mode not in ("live", "replay", "historical_eval") or (
        (mode == "historical_eval") != (m["provenance_mode"] == "historical_simulation")
    ):
        raise ValueError("证据来源与运行模式不一致")
    params = m | dict(seen=_seen_limit(m), initial=initial_only)
    bars = rows(
        db,
        """SELECT b.* FROM evidence_manifest_items i JOIN market_bars b
        ON i.record_id=b.id AND i.item_ref=b.bar_ref WHERE i.manifest_id=:id AND i.item_kind='bar'
        AND (:initial=0 OR i.added_at_step='initial') AND b.symbol=:symbol AND b.time_verified=1
        AND b.price_basis=:price_basis_pattern AND b.observed_at<=:cutoff_ts AND b.first_seen_at<=:seen
        ORDER BY b.timeframe,b.trade_date""",
        params,
    )
    events = rows(
        db,
        """SELECT e.* FROM evidence_manifest_items i JOIN market_events e ON e.id=i.record_id
        WHERE i.manifest_id=:id AND i.item_kind='event' AND i.item_ref=e.id AND :initial=0
        AND e.symbol=:symbol AND e.time_verified=1 AND e.published_at<=:cutoff_ts
        AND e.first_seen_at<=:seen ORDER BY e.published_at,e.id""",
        params,
    )
    count = db.execute(
        """SELECT count(*) FROM evidence_manifest_items WHERE manifest_id=:id
        AND (:initial=0 OR added_at_step='initial')""",
        params,
    ).fetchone()[0]
    if len(bars) + len(events) != count:
        raise ValueError("冻结证据未通过时效复核")
    daily = [b for b in bars if b["timeframe"] == "D"]
    frozen = json.loads(m["swings_snapshot_json"])
    result = dict(manifest=m, bars=bars, events=events, swings=frozen)
    if len(daily) > LIMITS["initial_daily_bars"]:
        result["expanded_swings"] = swings(daily)
    return result
