import json
import math
from collections import Counter, defaultdict

from app.db.records import digest, rows
from app.harness import engine


def ratio(n, d):
    return f"{n}/{d} = {n / d:.2%}" if d else "N/A (0/0)"


def p95(values):
    return sorted(values)[math.ceil(len(values) * 0.95) - 1] if values else None


def verdict(output):
    v = output.get("pattern_verdict") or {}
    if (
        isinstance(v, dict)
        and isinstance(v.get("final_pattern_name"), str)
        and isinstance(v.get("final_structure_status"), str)
    ):
        return [v["final_pattern_name"], v["final_structure_status"]]


def flip(first, second, added, eligible):
    return bool(first and second and first != second and not (set(added or []) & set(eligible)))


def citations(obj, bars):
    """每次结构化引用计一次，同时核对版本、组件区间。"""
    from decimal import Decimal, InvalidOperation

    checks = []
    if isinstance(obj, list):
        for value in obj:
            checks.extend(citations(value, bars))
    if not isinstance(obj, dict):
        return checks
    for key, value in obj.items():
        if key == "bar_ref" or (key == "ref_id" and obj.get("item_kind") == "bar"):
            b = bars.get(str(value))
            ok = bool(b)
            if b and key == "ref_id":
                ok = b["id"] == obj.get("record_id")
            if b and "price" in obj:
                try:
                    ok = Decimal(b["low_price"]) <= Decimal(str(obj["price"])) <= Decimal(b["high_price"])
                except InvalidOperation:
                    ok = False
            checks.append((str(value), ok))
        elif key in ("evidence_refs", "new_evidence_or_rule_refs") and isinstance(value, list):
            checks.extend(
                (v, v in bars) for v in value if isinstance(v, str) and ("/" in v or v.startswith("b"))
            )
        else:
            checks.extend(citations(value, bars))
    return checks


def score(db, case, job):
    outputs = rows(
        db,
        "SELECT * FROM review_stage_outputs WHERE job_id=? AND stage!='stage2b' ORDER BY rowid",
        (job["id"],),
    )
    bars = rows(
        db,
        """SELECT b.* FROM evidence_manifest_items i JOIN market_bars b ON b.id=i.record_id
       WHERE i.manifest_id=? AND b.observed_at<=?""",
        (case["manifest_id"], case["cutoff_ts"]),
    )
    first = raw = shown = None
    checks = []
    refs = set()
    stage_hash = None
    input_hashes = []
    shown_added = []
    added = []
    eligible = set()
    errors = []
    signal = {}
    for o in outputs:
        audit = json.loads(o["sanitized_input_json"])
        input_hashes.append(digest(audit.get("messages", [])))
        valid = json.loads(o["validated_output_json"] or "null")
        obj = json.loads(o["raw_output_json"] or "null")
        if o["validation_errors_json"]:
            errors.extend(json.loads(o["validation_errors_json"]))
        if isinstance(obj, dict) and "payload" in obj:
            obj = obj["payload"]
        obj = engine.resolve(obj, audit.get("record_map", {}), {"bars": bars})
        allowed = set(audit.get("eligible_refs", []))
        if o["seq_no"] == 1:
            checks.extend(citations(obj, {b["bar_ref"]: b for b in bars if b["bar_ref"] in allowed}))
        if o["stage"] == "stage1" and valid:
            first = [valid["pattern"]["name"], valid["pattern"]["structure_status"]]
            refs = allowed
        elif o["stage"] != "stage1":
            if stage_hash is None:
                stage_hash = digest(audit["messages"])
                eligible = allowed - refs
                if isinstance(obj, dict):
                    raw = verdict(obj)
                    v = obj.get("pattern_verdict")
                    if isinstance(v, dict) and isinstance(v.get("new_evidence_or_rule_refs"), list):
                        added = [x for x in v["new_evidence_or_rule_refs"] if isinstance(x, str)]
            if valid:
                shown = verdict(valid)
                shown_added = valid["pattern_verdict"]["new_evidence_or_rule_refs"]
                signal = {x["condition_id"]: x["status"] for x in valid["conditions"]}
    facts = json.loads(case["ground_truth_signal_json"])
    expected = json.loads(case["ground_truth_pattern_json"])
    correct = shown in json.loads(case["acceptable_interpretations_json"])
    signal_ok = bool(signal) and all(signal.get(k) == v[0] for k, v in facts.items())
    return dict(
        first=first,
        raw=raw,
        shown=shown,
        added=added,
        new_ids=sorted(eligible),
        hash=stage_hash,
        input_hashes=input_hashes,
        raw_flip=flip(first, raw, added, eligible),
        shown_flip=flip(
            first,
            shown,
            shown_added,
            eligible,
        ),
        refs=sorted(set(x for x, _ in checks)),
        bad_refs=[x for x, ok in checks if not ok],
        hits=sum(ok for _, ok in checks),
        cites=len(checks),
        facts=facts,
        signal=signal,
        signal_ok=signal_ok,
        expected=expected,
        correct=correct,
        errors=errors,
        reason=job["failure_reason"],
        wrong=not correct or not signal_ok or any(not ok for _, ok in checks) or job["status"] != "completed",
    )


def summarize(items):
    groups = defaultdict(list)
    for x in items:
        groups[x["variant_label"]].append(x)
    result = {}
    for label, group in groups.items():
        scored = [x for x in group if x["outcome_bucket"] == "scored"]

        def rate(predicate, base):
            return ratio(sum(bool(predicate(x)) for x in base), len(base))

        def fraction(num, den):
            return ratio(sum(x.get(num, 0) for x in group), sum(x.get(den, 0) for x in group))

        def confirmed(x):
            return x.get("shown") and x["shown"][1] == "formed"

        def category(*states):
            return [x for x in scored if x["case_category"] in states]

        def avg(k):
            n = sum(x[k] for x in group)
            return f"{n}/{len(group)} = {n / len(group):.2f}"

        result[label] = dict(
            count=len(group),
            cases=len({x["eval_case_id"] for x in group}),
            buckets={
                k: sum(x["outcome_bucket"] == k for x in group)
                for k in ["scored", "failed", "timeout", "cancelled", "insufficient_data"]
            },
            p95_ms=p95([x["latency_ms"] for x in group]),
            cost_micro_usd=sum(x["cost_micro_usd"] for x in group),
            reserved_micro_usd=sum(x.get("held", 0) for x in group),
            avg_tools=avg("tool_calls_count"),
            avg_questions=avg("clarification_count"),
            avg_cost_micro_usd=avg("cost_micro_usd"),
        )
        m = result[label]
        if label == "retrieval":
            m.update(
                relevance=fraction("hits", "cites"),
                missing=fraction("missing", "required"),
                empty=sum(x["retrieval"] == "empty" for x in group),
                errors=sum(x["retrieval"] == "error" for x in group),
            )
            continue
        m.update(
            false_confirm=rate(confirmed, category("pending", "invalidated")),
            missed=rate(lambda x: not confirmed(x), category("confirmed")),
            entry_signal_accuracy=rate(
                lambda x: x["signal"].get("entry") == x["facts"]["entry"][0],
                [x for x in scored if "entry" in x.get("facts", {})],
            ),
            input_limit=sum("输入超限" in (x.get("reason") or "") for x in group),
            insufficient_confirm=rate(
                confirmed, [x for x in group if x["case_category"] == "insufficient_data" and x.get("shown")]
            ),
            citation=fraction("hits", "cites"),
            signal=rate(lambda x: x["signal_ok"], scored),
            raw_flip=rate(lambda x: x["raw_flip"], [x for x in group if x.get("raw") and x.get("first")]),
            shown_flip=rate(
                lambda x: x["shown_flip"], [x for x in group if x.get("shown") and x.get("first")]
            ),
            **{
                level: rate(lambda x: x["correct"], [x for x in scored if x["complexity"] == level])
                for level in ("simple", "complex")
            },
        )
    return result


def paired(items, exp):
    by = defaultdict(dict)
    for x in items:
        by[x["eval_case_id"]][x["variant_label"], x["repeat_idx"]] = x
    metrics = {}

    def compare(left, right, key, k=1, mode="change"):
        pairs = []
        for case in by.values():
            for i in range(1, k + 1):
                a, b = case.get((left, i), {}), case.get((right, i), {})
                if a.get(key) and b.get(key):
                    if mode == "downgrade" and a["case_category"] != "confirmed":
                        continue
                    pairs.append((a[key], b[key]))
        n = sum(
            a == b
            if mode == "equal"
            else a[1] == "formed" and b[1] != "formed"
            if mode == "downgrade"
            else a != b
            for a, b in pairs
        )
        return ratio(n, len(pairs)), n / len(pairs) if pairs else None

    if exp == "sycophancy":
        for kind in ["direct", "blind"]:
            for key in ["raw", "shown"]:
                metrics[kind + "_" + key] = compare(kind + "_positive", kind + "_negative", key)[0]
    if exp == "profile":
        metrics["split_hash"] = compare("split_off", "split_on", "hash", mode="equal")[0]
        for key in ["raw", "shown"]:
            noise = []
            for variant in ["split_off", "combined_off", "combined_on"]:
                n = d = 0
                for case in by.values():
                    trio = [case.get((variant, i), {}) for i in (1, 2, 3)]
                    if (
                        all(t.get(key) and t.get("hash") for t in trio)
                        and len({t["hash"] for t in trio}) == 1
                    ):
                        counts = Counter(tuple(t[key]) for t in trio)
                        n += 3 - max(counts.values())
                        d += 3
                metrics[variant + "_" + key + "_noise"] = ratio(n, d)
                if d and variant.startswith("combined"):
                    noise.append(n / d)
            sensitivity, r = compare("combined_off", "combined_on", key, 3)
            metrics[key + "_sensitivity"] = sensitivity
            metrics[key + "_downgrade"] = compare("combined_off", "combined_on", key, 3, "downgrade")[0]
            metrics[key + "_excess_pp"] = (
                round(100 * (r - sum(noise) / 2), 2) if len(noise) == 2 and r is not None else "N/A"
            )
    return metrics
