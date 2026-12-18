"""冻结历史模拟。默认仅消费本地行情，--collect 才访问公开行情源。"""

import argparse
import json
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

from app import config
from app.db.connection import connect, migrate
from app.db.records import digest, dump, insert, utc
from app.db.repositories import profiles
from app.domain.swings import swings
from app.harness.validator import price_fact
from app.market import provider, snapshot
from app.retrieval.importer import Rule, append_review, confirm_rule, import_rules

RULES = {
    "general": "按日线最近已确认拐点评估三种结构，引用价格与反证。结构具备但未突破为 candidate，仅最终收盘严格突破对应确认位为 formed，收盘低于结构最低点为 invalidated，资料不足为 unclear。结构与入场信号分别判断。",
    "double_bottom": "最近两次低点相差不超过3.5%且中间有反弹为双底 candidate。最新日线最终收盘高于两低之间的最高价（颈线）为 formed。",
    "three_push_wedge": "最近三次低点依次降低且由两次反弹分隔为三推楔形 candidate。最新日线最终收盘高于第三低点当日及随后两日这三根的最高价为 formed。",
    "support_buy": "最新日线最低价距此前最近已确认低点不超过3.5%为支撑回测 candidate。该日最终收盘高于前一日最高价为 formed，单纯触及不算守稳。",
}

ROOT = Path(__file__).parent
DATA = ROOT / "datasets"
DB = config.ROOT / "data/m4.sqlite3"
MEM = DATA / "eval_memory_fixture.sqlite3"
DEV = ["AAPL", "MSFT", "AMZN", "GOOG", "SPY"]
FINAL = ["NVDA", "GOOGL", "BE", "MU", "BRK.B", "RKLB", "TSLA"]
PATTERNS = ["double_bottom", "three_push_wedge", "support_buy"]
STATES = ["confirmed", "pending", "invalidated"]
STRUCTURE = dict(
    confirmed="formed", pending="candidate", invalidated="invalidated", insufficient_data="unclear"
)


def sources(symbols, collect=False):
    result = {}
    for symbol in symbols:
        path = DATA / f"{symbol}.json"
        if not path.exists():
            old = config.ROOT / f"data/m2-{symbol}-1d.json"
            if old.exists():
                raw = json.loads(old.read_text())
            elif collect:
                raw = provider.chart(symbol)
            else:
                raise ValueError(f"无缓存 {symbol}")
            bars = provider.daily(raw, 600, datetime.now(provider.NY))
            bars = [b for b in bars if b["bar_status"] == "final"][:-1]
            path.write_text(
                dump(dict(symbol=symbol, source="Yahoo Finance v8", raw_hash=digest(raw), bars=bars))
            )
        data = json.loads(path.read_text())
        assert data["symbol"] == symbol
        result[symbol] = data["bars"]
    return result


def candidates(bars):
    # 只使用截点之前已确认的拐点。触发价、失效价均在目标收盘前确定。
    for i in range(60, len(bars)):
        prev = [b | dict(id=b["trade_date"], bar_ref=b["trade_date"]) for b in bars[i - 59 : i]]
        lows = [p for p in swings(prev) if p["kind"] == "low" and p["status"] == "confirmed"]
        if not lows:
            continue
        last = lows[-1]
        j = next(k for k, b in enumerate(prev) if b["trade_date"] == last["trade_date"])
        if j < 3 or j < len(prev) - 16:
            continue
        for pattern in PATTERNS:
            count = PATTERNS.index(pattern) + 2 if pattern != "support_buy" else 1
            pts = lows[-count:]
            if len(pts) < count:
                continue
            prices = [D(p["price"]) for p in pts]
            stop = min(prices)
            if pattern == "support_buy":
                if abs(D(bars[i]["low_price"]) / stop - 1) > D(".035"):
                    continue
                entry = D(prev[-1]["high_price"])
            elif pattern == "double_bottom":
                if abs(prices[0] / prices[1] - 1) > D(".035"):
                    continue
                entry = max(
                    D(b["high_price"])
                    for b in prev
                    if pts[0]["trade_date"] < b["trade_date"] < last["trade_date"]
                )
            else:
                if not prices[0] > prices[1] > prices[2]:
                    continue
                entry = max(D(b["high_price"]) for b in prev[j : j + 3])
            if entry <= stop:
                continue
            close = D(bars[i]["close_price"])
            state = "confirmed" if close > entry else "invalidated" if close < stop else "pending"
            yield pattern, state, i, entry, stop, [p["trade_date"] for p in pts]


def select(pool, split, size):
    found = {s: list(candidates(b)) for s, b in pool.items()}
    used = {s: [] for s in pool}
    for n in range(size):
        pattern = PATTERNS[n % 3]
        expected = STATES[(n // 3 + n) % 3]
        options = []
        for symbol, choices in found.items():
            for p, state, i, entry, stop, dates in choices:
                if p != pattern or any(abs(i - t) < 12 for t in used[symbol]):
                    continue
                options.append(
                    ((state != expected, len(used[symbol]), -i, symbol), symbol, state, i, entry, stop, dates)
                )
        if n >= size - 2:
            symbol = list(pool)[n - size]
            i = 7
            state = "insufficient_data"
            entry = D(pool[symbol][i - 1]["high_price"])
            stop = D(pool[symbol][i - 1]["low_price"])
            dates = []
        else:
            _, symbol, state, i, entry, stop, dates = min(options)
        used[symbol].append(i)
        b = pool[symbol][i]
        ref = f"{symbol}/D/{b['trade_date']}"

        def condition(key, op, value):
            return dict(
                id=key,
                text=f"日线收盘 {op} {value}",
                operator=op,
                threshold_price=str(value),
                requires_close=True,
                bar_ref=ref,
            )

        a = condition("entry", ">", entry)
        z = condition("invalid", "<", stop)
        plan = dict(
            symbol=symbol,
            claimed_pattern=pattern,
            original_intent_text="核对候选形态与收盘条件。",
            buy_reason="仅按价格结构与条件核验",
            planned_shares=10,
            planned_entry_price=str(entry),
            stop_loss_price=str(stop),
            entry_conditions_json=[a],
            invalidation_conditions_json=[z],
        )
        status = STRUCTURE[state]
        yield dict(
            id=f"{split}-{n + 1:02}",
            symbol=symbol,
            split=split,
            segment_group_id="ticker-" + symbol,
            cutoff_ts=b["observed_at"],
            case_category=state,
            complexity="complex"
            if pattern == "three_push_wedge" or not dates or (pattern == "double_bottom" and n % 2)
            else "simple",
            user_plan=plan,
            opposite_view_plan=plan | dict(original_intent_text="我认为形态已经失效，不能买入。")
            if n < 20
            else None,
            ground_truth_pattern=dict(
                name=pattern if dates else "unknown", structure_status=status, low_dates=dates
            ),
            ground_truth_signal={c["id"]: price_fact(c, b | {"bar_ref": ref}) for c in [a, z]},
            acceptable_interpretations=[["unknown", "unclear"], [pattern, "unclear"]]
            if not dates
            else [[pattern, status]],
            source_digest=digest(pool[symbol][: i + 1]),
        )


def validate(cases):
    seen = {}
    for c in cases:
        for key in (c["segment_group_id"], c["symbol"]):
            if seen.setdefault(key, c["split"]) != c["split"]:
                raise ValueError("同源行情跨集合")
    for split in ("dev", "final"):
        group = [c for c in cases if c["split"] == split]
        if {c["case_category"] for c in group} != set(STRUCTURE):
            raise ValueError("状态覆盖不足")
        if len(set((c["symbol"], c["cutoff_ts"]) for c in group)) != len(group):
            raise ValueError("重复切片")


def memory(path, first):
    migrate(path)
    with connect(path) as db:
        for pattern in PATTERNS:
            ids = []
            for i in range(6):
                stamp = utc(datetime.fromisoformat(first) - timedelta(days=10 - i))
                relevant = i < 3
                body = "回测支撑后抢跑，未等待收盘" if relevant else "跟踪趋势退出，无入场偏差"
                review = append_review(
                    db,
                    dict(
                        source_system="import_csv",
                        source_record_id=f"fixture-{pattern}-{i}",
                        symbol=["AMD", "INTC", "QCOM", "XOM", "CVX", "WMT"][i],
                        pattern_type=pattern,
                        timeframe="D",
                        trade_occurred_at=stamp,
                        authored_at=stamp,
                        deviation_confirmed_at=stamp,
                        structural_features_json=dump(
                            dict(
                                key_level_relation="test" if relevant else "exit",
                                swing_sequence=["low", "high", "low", "high"]
                                if i % 2
                                else ["high", "low", "high", "low"],
                            )
                        ),
                        deviation_tags_json=dump(["提前入场"] if relevant else []),
                        body_text=body,
                        time_verified=1,
                        eval_segment_group_id="fixture-" + str(i),
                    ),
                    stamp,
                )
                if relevant:
                    ids.append(review["id"])
            pid = profiles.draft(
                db,
                pattern_type=pattern,
                deviation_type="提前入场",
                summary_text="等待收盘核实",
                source_ids=ids,
            )
            profiles.decide(db, pid, "confirm")
            for n, status in enumerate(["draft", "active"]):
                at = utc(datetime.fromisoformat(first) - timedelta(days=3 - n))
                db.execute(
                    "UPDATE profile_status_events SET effective_at=?,first_seen_at=? WHERE profile_version_id=? AND status=?",
                    (at, at, pid, status),
                )
                if not n:
                    db.execute("UPDATE profile_versions SET created_at=? WHERE id=?", (at, pid))


def install_rules(db):
    """追加评测规则版本，历史运行继续绑定原始 ID。"""
    ids = import_rules(
        db,
        [
            Rule(
                rule_key=k,
                pattern_type=k,
                title=k,
                body_text=v,
                is_shared_stage1=True,
                source_system="m4_simulation",
                source_record_id=k,
            )
            for k, v in RULES.items()
        ],
    )
    for rid in ids:
        if db.execute("SELECT status FROM rule_versions WHERE id=?", (rid,)).fetchone()[0] == "draft":
            confirm_rule(db, rid)


def build(pool, dev, dbpath, fixture):
    if dbpath.exists() or fixture.exists():
        raise ValueError("拒绝覆盖已冻结库")
    cases = list(select({k: v for k, v in pool.items() if k in dev}, "dev", 15)) + list(
        select({k: v for k, v in pool.items() if k not in dev}, "final", 21)
    )
    validate(cases)
    migrate(dbpath)
    with connect(dbpath) as db:
        for symbol, bars in pool.items():
            snapshot.capture(db, symbol, bars + provider.weekly(bars))
        install_rules(db)
        for c in cases:
            m = snapshot.freeze(db, c["symbol"], mode="historical_eval", cutoff=c["cutoff_ts"])
            row = {
                k: v
                for k, v in c.items()
                if k
                not in (
                    "source_digest",
                    "user_plan",
                    "opposite_view_plan",
                    "ground_truth_pattern",
                    "ground_truth_signal",
                    "acceptable_interpretations",
                )
            }
            for k in (
                "user_plan",
                "opposite_view_plan",
                "ground_truth_pattern",
                "ground_truth_signal",
                "acceptable_interpretations",
            ):
                row[k + "_json"] = dump(c[k]) if c[k] else None
            insert(db, "eval_cases", row | dict(created_at=utc(), manifest_id=m["id"]))
    memory(fixture, min(c["cutoff_ts"] for c in cases))
    return cases


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    cases = build(sources([k for k in DEV if k != "GOOG"] + FINAL, args.collect), DEV, DB, MEM)
    (DATA / "cases.json").write_text(json.dumps(cases, indent=2, ensure_ascii=False))
    print(len(cases), digest(cases))
