"""无网络、无模型。按中英文混合请求估算长度，不将其当作账单用量。"""

from app.config import LIMITS
from app.db.records import dump
from app.domain.swings import swings


class InputLimit(ValueError):
    pass


def count_tokens(messages):
    # 保留消息封装余量。预算预留时另加模型安全系数，避免在此重复放大。
    total = 64
    for message in messages:
        text = message["content"]
        ascii_count = len(text.encode("ascii", "ignore"))
        total += 16 + (ascii_count + 1) // 2 + (len(text) - ascii_count)
    return total


def compact(system, context, evidence, history, *, critical=(), kb_system=None):
    daily = [b for b in evidence["bars"] if b["timeframe"] == "D"]
    weekly = [b for b in evidence["bars"] if b["timeframe"] == "W"]
    if not daily:
        raise InputLimit("证据不足：缺少日线")
    points = evidence.get("expanded_swings", evidence["swings"]) + swings(weekly)
    keys = set(critical) | {p["bar_ref"] for p in points}
    if not keys <= {b["bar_ref"] for b in evidence["bars"]}:
        raise InputLimit("证据不足：关键记录缺失")
    limits = LIMITS
    structured = len(daily) > limits["initial_daily_bars"] or bool(weekly)
    n = limits["recent_bars"] if structured else len(daily)
    folded = False
    context = context.copy()
    knowledge = list(context.pop("knowledge_cards", ()))
    total_kb = len(knowledge)
    # bar_ref 在单一清单内唯一。短编号只用于传输，原始版本映射保存在审计输入中。
    aliases = {b["id"]: f"b{i}" for i, b in enumerate(evidence["bars"])}
    events = [
        {
            k: e[k]
            for k in (
                "id",
                "event_type",
                "title",
                "summary",
                "event_date",
                "published_at",
                "first_seen_at",
                "source_name",
                "source_version",
                "uncertainty_note",
            )
        }
        for e in evidence["events"]
    ]
    while True:
        keep = set(critical) | {b["bar_ref"] for b in daily[-n:] + weekly[-n:]}
        selected = [b for b in evidence["bars"] if b["bar_ref"] in keep]
        market = dict(
            columns="bar_ref record_id open high low close volume status",
            recent_bars=[
                [
                    b["bar_ref"],
                    aliases[b["id"]],
                    b["open_price"],
                    b["high_price"],
                    b["low_price"],
                    b["close_price"],
                    b["volume"],
                    b["bar_status"],
                ]
                for b in selected
            ],
            swing_columns="record_id type price status change_pct",
            pivot_bars=[
                [b["bar_ref"], aliases[b["id"]], b["bar_status"]]
                for b in evidence["bars"]
                if b["bar_ref"] in keys - keep
            ],
            swings=[
                [aliases[p["record_id"]], p["kind"], p["price"], p["status"], p["change_pct"]] for p in points
            ],
            key_levels=[[p["price"], aliases[p["record_id"]]] for p in points],
            events=events,
        )
        cards = []
        for h in history:
            if not folded:
                cards.append(h)
                continue
            card = h["card"].copy()
            card["record_ids"] = [aliases.get(r, r) for r in card.get("record_ids", [])]
            cards.append(card)
        data = context | {"market": market, "history": cards}
        if knowledge:
            data["knowledge_cards"] = knowledge
        instruction = kb_system if knowledge and kb_system else system
        messages = [{"role": "system", "content": instruction}, {"role": "user", "content": dump(data)}]
        size = count_tokens(messages)
        if not folded and (
            size >= limits["compression_threshold_tokens"] or size > limits["max_input_tokens"]
        ):
            folded = True
            continue
        if size <= limits["max_input_tokens"]:
            result = dict(
                messages=messages,
                estimated_input_tokens=size,
                record_map={aliases[b["id"]]: b["id"] for b in evidence["bars"]},
                kept=n,
                folded=folded,
            )
            if total_kb:
                result.update(kb_kept=len(knowledge), kb_trimmed=total_kb - len(knowledge))
            return result
        if knowledge:
            knowledge.pop()
            continue
        if n <= limits["min_recent_bars"]:
            raise InputLimit("输入超限：无法同时保留关键拐点、反证与最近 K 线")
        n = min(n - 1, limits["recent_bars"])
