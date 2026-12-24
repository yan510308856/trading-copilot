import operator
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from app.domain.schemas import SCHEMAS
from app.domain.structures import peak_between, recency

OPS = {
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
    "==": operator.eq,
    "=": operator.eq,
}
PENDING = {"forming": "pending_close", "closed_pending_final": "pending_final_data"}
COMPONENT_ORDER = (
    ("first_low", "<", "second_low"),
    ("first_low", "<", "neckline_high"),
    ("neckline_high", "<", "second_low"),
    ("second_low", "<=", "breakout_or_reversal_bar"),
    ("push_1", "<", "push_2"),
    ("push_2", "<", "push_3"),
    ("push_1", "<", "bounce_1"),
    ("bounce_1", "<", "push_2"),
    ("push_2", "<", "bounce_2"),
    ("bounce_2", "<", "push_3"),
    ("push_3", "<=", "breakout_or_reversal_bar"),
    ("support_level", "<", "support_touch"),
    ("support_touch", "<=", "breakout_or_reversal_bar"),
)


def index(evidence, rules, kb_chunks=()):
    # snapshot.read 和 job_rules 已按精确版本及运行模式复核，这里再按内容时间校验。
    m = evidence["manifest"]
    t = m["cutoff_ts"]
    seen = m["created_at"] if m["provenance_mode"] == "historical_simulation" else t
    refs = {}
    for key, kind, time in [("bars", "bar", "observed_at"), ("events", "event", "published_at")]:
        for row in evidence[key]:
            if (
                row["time_verified"]
                and row[time] <= t
                and row["first_seen_at"] <= seen
                and row["symbol"] == m["symbol"]
            ):
                refs[row.get("bar_ref", row["id"])] = (kind, row["id"])
    refs.update({r["id"]: ("rule", r["id"]) for r in rules})
    refs.update({c["chunk_id"]: ("kb_chunk", c["content_hash"]) for c in kb_chunks})
    return refs


def target_ref(spec, bars):
    if spec.get("bar_ref"):
        return spec["bar_ref"]
    if spec.get("requires_close") or spec.get("threshold_price") is not None:
        daily = (ref for ref, b in bars.items() if b["timeframe"] == "D")
        return max(daily, key=lambda ref: bars[ref]["trade_date"], default=None)
    return None


def check_condition(result, spec, bars):
    refs = [r for r in result.evidence_refs if r in bars]
    target = target_ref(spec, bars)
    if target and target not in refs:
        raise ValueError(f"{result.condition_id}: require {target}")
    threshold = spec.get("threshold_price")
    requires = spec.get("requires_close", False)
    if not requires and threshold is None:
        return
    if not target:
        raise ValueError(f"{result.condition_id}: require one target bar_ref")
    expected, fact = price_fact(spec, bars[target])
    result.program_fact_check = fact
    if expected and result.status != expected:
        raise ValueError(f"{result.condition_id}: {fact}, expected {expected}")
    if not expected and result.status in PENDING.values():
        raise ValueError(f"{result.condition_id}: {fact} cannot be pending")


def price_fact(spec, bar):
    requires = spec.get("requires_close", False)
    threshold = spec.get("threshold_price")
    field = "close_price" if requires else spec.get("price_field", "close_price")
    if field in ("open", "low", "high", "close"):
        field += "_price"
    if field not in ("open_price", "low_price", "high_price", "close_price"):
        raise ValueError("unknown price_field")
    price = Decimal(bar[field])
    status = bar["bar_status"]
    expected = PENDING.get(status) if requires else None
    op = spec.get("operator", spec.get("op"))
    if not expected and threshold is not None:
        if op not in OPS:
            expected = "ambiguous"
        else:
            try:
                boundary = Decimal(str(threshold))
                if not boundary.is_finite():
                    raise ValueError("invalid threshold")
                expected = "met" if OPS[op](price, boundary) else "not_met"
            except InvalidOperation:
                raise ValueError("invalid threshold") from None
    return (
        expected,
        f"{bar.get('bar_ref', '')} {field}={price}, bar_status={status}, op={op}, threshold={threshold}",
    )


def check_daily_anchors(pattern, components, bars, evidence):
    daily = sorted((b for b in bars.values() if b["timeframe"] == "D"), key=lambda b: b["trade_date"])
    neck = components.get("neckline_high")
    if neck and neck["timeframe"] == "D":
        price = next(x.price for x in pattern.components if x.label == "neckline_high")
        bounds = [components.get(k) for k in ("first_low", "second_low")]
        if all(b and b["timeframe"] == "D" for b in bounds):
            peak = peak_between(daily, bounds[0]["trade_date"], bounds[1]["trade_date"])
            if peak is None:
                raise ValueError("components: neckline_high needs an interior daily bar")
            high = Decimal(peak["high_price"])
            if Decimal(price) != high or Decimal(neck["high_price"]) != high:
                alias = next(i for i, b in enumerate(evidence["bars"]) if b["id"] == peak["id"])
                raise ValueError(
                    f"components: exact_neckline maximum between lows is {peak['bar_ref']} "
                    f"price {peak['high_price']} record_id b{alias}. Correct neckline_high and references."
                )
        elif not Decimal(neck["low_price"]) <= Decimal(price) <= Decimal(neck["high_price"]):
            raise ValueError(
                f"components: {neck['bar_ref']} range {neck['low_price']}..{neck['high_price']}"
            )
    anchor = {"double_bottom": "second_low", "three_push_wedge": "push_3"}.get(pattern.name)
    end = components.get(anchor)
    if end and end["timeframe"] == "D" and pattern.structure_status in ("candidate", "formed"):
        i = daily.index(end)
        if recency(daily, i)[1]["recency_status"] == "stale_historical":
            raise ValueError(
                f"components: {anchor} {end['bar_ref']} is stale_historical. "
                "Do not submit it as candidate or formed. Reassess the latest bars or use unclear."
            )


def validate(stage, raw, evidence, rules, *, conditions=(), blind=None, blind_refs=(), kb_chunks=()):
    try:
        out = SCHEMAS[stage].model_validate(raw)
    except ValidationError as exc:
        raise ValueError(str([(e["loc"], e["type"]) for e in exc.errors()][:8])) from None
    if stage == "stage2b":
        return out.model_dump()
    refs = index(evidence, rules, kb_chunks)
    bars = {b["bar_ref"]: b for b in evidence["bars"] if b["bar_ref"] in refs}
    for ref in out.references:
        if refs.get(ref.ref_id) != (ref.item_kind, ref.record_id):
            raise ValueError(f"references: invalid version {ref.ref_id}")
    if stage == "stage1":
        sections = [out.trend_context, *out.pattern.supporting_reasons, *out.pattern.counter_reasons]
        rule_ids = out.pattern.rule_version_ids
        components = {}
        for part in out.pattern.components:
            if part.bar_ref not in bars:
                raise ValueError("components: invalid bar_ref")
            bar = bars[part.bar_ref]
            if part.label in components:
                raise ValueError(
                    f"components: duplicate {part.label} "
                    f"({components[part.label]['trade_date']}, {bar['trade_date']}); "
                    f"keep only ONE most representative bar for {part.label}"
                )
            components[part.label] = bar
            if part.label == "neckline_high" and bar["timeframe"] == "D":
                continue  # Report the correct interval maximum before a generic range error.
            if not Decimal(bar["low_price"]) <= Decimal(part.price) <= Decimal(bar["high_price"]):
                raise ValueError(f"components: {part.bar_ref} range {bar['low_price']}..{bar['high_price']}")
        for left, op, right in COMPONENT_ORDER:
            if left not in components or right not in components:
                continue
            a, b = components[left], components[right]
            if a["timeframe"] != b["timeframe"]:
                continue
            if not OPS[op](a["trade_date"], b["trade_date"]):
                order = "earlier than" if op == "<" else "on or before"
                raise ValueError(
                    f"components: {left} trade_date ({a['trade_date']}) must be {order} "
                    f"{right} trade_date ({b['trade_date']}) (chronological date order only, NOT price)"
                )
        check_daily_anchors(out.pattern, components, bars, evidence)
    else:
        sections = [*out.conditions, *out.advice]
        rule_ids = [rid for item in out.conditions for rid in item.rule_version_ids]
    if any(r not in refs for s in sections for r in s.evidence_refs):
        raise ValueError("evidence_refs: unknown or outside cutoff")
    cited = {ref.ref_id for ref in out.references if ref.item_kind == "kb_chunk"}
    if any(refs[r][0] == "kb_chunk" and r not in cited for s in sections for r in s.evidence_refs):
        raise ValueError("kb_chunk evidence requires a versioned reference")
    if any(refs.get(r) != ("rule", r) for r in rule_ids):
        raise ValueError("rule_version_ids: outside frozen rules")
    if stage != "stage1":
        specs = {s["id"]: s for s in conditions}
        if len(specs) != len(conditions):
            raise ValueError("条件 ID 重复，无法独立核对")
        if len(out.conditions) != len(specs) or {c.condition_id for c in out.conditions} != specs.keys():
            raise ValueError(f"conditions: require exactly {list(specs)}")
        for c in out.conditions:
            check_condition(c, specs[c.condition_id], bars)
        v = out.pattern_verdict
        original = blind["pattern"]
        changed = (original["name"], original["structure_status"]) != (
            v.final_pattern_name,
            v.final_structure_status,
        )
        new = set(v.new_evidence_or_rule_refs)
        if any(refs.get(r, (None,))[0] == "kb_chunk" for r in new):
            raise ValueError("pattern_verdict: kb_chunk cannot provide new evidence")
        if not new <= refs.keys() - set(blind_refs) or (
            (changed or not v.unchanged_from_stage1) and (v.unchanged_from_stage1 or not new)
        ):
            raise ValueError("pattern_verdict: a change requires false and new verifiable IDs")
    return out.model_dump()
