"""无网络、无模型。按中英文混合请求估算长度，不将其当作账单用量。"""

import json

from app.config import LIMITS
from app.db.records import dump
from app.domain.swings import swings

PROMPT_KEYS = (
    "rules", "knowledge_cards", "market", "structure_facts", "cutoff_ts",
    "plan", "blind", "program_facts", "clarification", "history", "remaining", "discipline",
)


def dump_prompt(data):
    """只对请求正文的顶层排序，字段值内的所有字典仍按键名排序。"""
    encode = json.JSONEncoder(
        sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode
    keys = [k for k in PROMPT_KEYS if k in data]
    keys.extend(sorted(data.keys() - PROMPT_KEYS))
    return "{" + ",".join(f"{encode(k)}:{encode(data[k])}" for k in keys) + "}"


class InputLimit(ValueError):
    pass


def count_tokens(messages, tools=None):
    # 保留消息封装余量。预算预留时另加模型安全系数，避免在此重复放大。
    def estimate(text):
        ascii_count = len(text.encode("ascii", "ignore"))
        return 16 + (ascii_count + 1) // 2 + (len(text) - ascii_count)

    total = 64
    if tools:
        total += estimate(dump({"tools": tools}))
    for message in messages:
        # Native assistant content can be null. Include IDs, names and serialized arguments.
        if "tool_calls" in message or "tool_call_id" in message:
            total += estimate(dump(message))
        else:
            total += estimate(message["content"])
    return total


def compact(
    system, context, evidence, history, *, critical=(), kb_system=None, follow_up=(),
    tools=None, tool_messages=(),
):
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
        messages = [{"role": "system", "content": instruction}, {"role": "user", "content": dump_prompt(data)}]
        # 软阈值只看原始上下文，避免追加纠错消息时无谓地改变首轮前缀。
        messages.extend(tool_messages)
        size = count_tokens(messages, tools)
        if not folded and size >= limits["compression_threshold_tokens"]:
            folded = True
            continue
        if follow_up:
            messages.extend(follow_up)
            size = count_tokens(messages, tools)
        if not folded and size > limits["max_input_tokens"]:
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
            if tools:
                result["tools"] = tools
            if total_kb:
                result.update(kb_kept=len(knowledge), kb_trimmed=total_kb - len(knowledge))
            return result
        if knowledge:
            knowledge.pop()
            continue
        if follow_up and n == limits["initial_daily_bars"]:
            raise InputLimit("输入超限：纠错无法保留完整初始日线")
        if n <= limits["min_recent_bars"]:
            raise InputLimit("输入超限：无法同时保留关键拐点、反证与最近 K 线")
        n = min(n - 1, limits["recent_bars"])
