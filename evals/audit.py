"""只读复核已完成的 M4 调用、对照输入和费用。永不请求模型。"""

import json
from collections import defaultdict

from app import config
from app.db.connection import connect
from app.db.records import digest, rows
from app.services.evaluations import items

from evals.dataset import DB, ROOT
from evals.metrics import p95, paired, ratio, summarize


def check_ledger(db, ledger):
    calls = {
        c["call_id"]: c for c in rows(ledger, "SELECT * FROM llm_calls WHERE substr(eval_run_id,1,3)='m4_'")
    }
    seen = set()
    for row in rows(db, "SELECT * FROM eval_run_items"):
        score = json.loads(row["scores_json"])
        if score.get("reused"):
            assert row["cost_micro_usd"] == 0
            original = db.execute(
                "SELECT review_job_id FROM eval_run_items WHERE id=?", (score["reused"],)
            ).fetchone()
            assert original == (row["review_job_id"],)
            continue
        cost = 0
        for cid in score.get("call_ids", []):
            c = calls[cid]
            assert c["eval_run_id"] == row["eval_run_id"] and c["ledger_type"] == "eval" and cid not in seen
            seen.add(cid)
            cost += c["actual_micro_usd"] or 0
        assert cost == row["cost_micro_usd"]
    assert seen == calls.keys()
    return (
        len(seen),
        sum(c["actual_micro_usd"] or 0 for c in calls.values()),
        sum(
            c["reserved_micro_usd"]
            for c in calls.values()
            if c["status"] not in ("settled", "reconciled_manual")
        ),
    )


def controls(db, rid):
    groups = defaultdict(dict)
    for row in rows(
        db,
        """SELECT i.eval_case_id cid,i.variant_label v,i.repeat_idx k,i.scores_json scores,o.sanitized_input_json audit
        FROM eval_run_items i JOIN review_stage_outputs o ON i.review_job_id=o.job_id AND o.stage IN ('stage2a','stage2_combined') AND o.seq_no=1 WHERE i.eval_run_id=?""",
        (rid,),
    ):
        messages = json.loads(row["audit"])["messages"]
        payload = json.loads(messages[1]["content"])
        variant = row["v"]
        if variant.startswith(("blind_", "direct_")):
            payload["plan"].pop("original_intent_text")
        if variant.startswith("combined_"):
            reminders = payload["discipline"].pop("reminders")
            assert bool(reminders) == variant.endswith("_on")
        groups[(row["cid"], row["k"])][variant] = (digest([messages[0], payload]), json.loads(row["scores"]))
    results = []
    for arm, left, right in [
        ("direct", "direct_positive", "direct_negative"),
        ("blind", "blind_positive", "blind_negative"),
        ("combined", "combined_on", "combined_off"),
        ("split", "split_on", "split_off"),
    ]:
        pairs = [(key, p[left], p[right]) for key, p in groups.items() if left in p and right in p]
        if not pairs:
            continue
        same = [(key, a, b) for key, (ha, a), (hb, b) in pairs if ha == hb]
        differences = [
            f"{cid}#{k}" for (cid, k), a, b in same if a["raw"] and b["raw"] and a["raw"] != b["raw"]
        ]
        results.append(
            f"{arm} · 仅去掉实验变量后输入相同 {ratio(len(same), len(pairs))}，原始差异题号 {', '.join(differences) or '无'}"
        )
    return results


def compare_final(db, ledger, runs, folder):
    """复核同一冻结题库的首轮与复测，旧指标从原始逐题数据重算。"""
    experiments = ("retrieval", "model", "strategy", "profile")
    finals = [r for r in runs if r["split"] == "final" and r["experiment_type"] in experiments]
    if not finals:
        return []

    def lineage(r):
        return json.loads(r["config_json"])["lineage"]

    def bundle(r):
        cfg = json.loads(r["config_json"])
        if cfg.get("matched_from"):
            return next(
                json.loads(x["config_json"])["fingerprint"] for x in finals if x["id"] == cfg["matched_from"]
            )
        return cfg["fingerprint"]

    def batch(key):
        return {r["experiment_type"]: r for r in finals if bundle(r) == key}

    old, new = batch(bundle(finals[0])), batch(bundle(finals[-1]))
    if old == new or len(old) != 4 or len(new) != 4:
        return []
    if any(lineage(old["model"])[k] != lineage(new["model"])[k] for k in ("cases", "memory", "models")):
        return []

    def eligible(group):
        return {
            (x["variant_label"], x["eval_case_id"])
            for exp in ("model", "strategy")
            for x in items(db, group[exp]["id"])
            if x["outcome_bucket"] == "scored" and x["case_category"] == "confirmed" and not x.get("reused")
        }

    common = eligible(old) & eligible(new)

    def result(group):
        data = {exp: items(db, r["id"]) for exp, r in group.items()}
        m = {exp: summarize(entries) for exp, entries in data.items()}
        table = {"检索相关率": m["retrieval"]["retrieval"]["relevance"]}
        for label in ("deepseek_fixed", "openai_fixed", "deepseek_agent"):
            source = "strategy" if label.endswith("agent") else "model"
            arm = m[source][label]
            matched = [
                x
                for x in data[source]
                if x["variant_label"] == label and (label, x["eval_case_id"]) in common
            ]
            table[label + " · 共同可评分成立题漏报"] = ratio(
                sum(x["shown"][1] != "formed" for x in matched), len(matched)
            )
            table[label + " · 失败 / 超时"] = f"{arm['buckets']['failed']} / {arm['buckets']['timeout']}"
            for title, k in [
                ("结构漏报", "missed"),
                ("入场信号正确", "entry_signal_accuracy"),
                ("错误确认", "false_confirm"),
                ("引用准确", "citation"),
                ("P95 ms", "p95_ms"),
            ]:
                table[label + " · " + title] = arm[k]
        profile = data["profile"]
        denied = sum("预算不足" in (x.get("reason") or "") and not x.get("call_ids") for x in profile)
        table["画像 · 输入超限"] = ratio(
            sum(x["input_limit"] for x in m["profile"].values()), len(profile) - denied
        )
        table["画像 · 预算拒绝派发"] = denied
        for bucket in ("scored", "failed", "timeout", "cancelled"):
            table["画像 · " + bucket] = ratio(
                sum(x["buckets"][bucket] for x in m["profile"].values()), len(profile)
            )
        table["画像 · 记录覆盖"] = ratio(len(profile), json.loads(group["profile"]["config_json"])["planned"])
        pair = paired(profile, "profile")
        table["画像 · split 哈希一致"] = pair["split_hash"]
        for arm in ("split_off", "combined_off", "combined_on"):
            table["画像 · " + arm + " 三次自然波动"] = pair[arm + "_shown_noise"]
        table["画像 · combined 原始差异"] = pair["raw_sensitivity"]
        table["画像 · combined 展示差异"] = pair["shown_sensitivity"]
        return table

    before, after = result(old), result(new)
    ids = [r["id"] for r in new.values()]
    prior = json.loads(new["profile"]["config_json"]).get("repeat_from")
    if prior:
        ids.append(prior)
    calls = rows(
        ledger,
        "SELECT * FROM llm_calls WHERE eval_run_id IN (SELECT value FROM json_each(?))",
        (json.dumps(ids),),
    )
    settled = [c for c in calls if c["status"] == "settled"]
    factors = lineage(new["model"])["models"]
    safe = sum(
        c["actual_input_tokens"]
        <= min(
            lineage(new["model"])["limits"]["max_input_tokens"],
            c["estimated_input_tokens"] * factors[c["model_provider"]]["tokenizer_safety_factor"],
        )
        for c in settled
    )
    cost = sum(c["actual_micro_usd"] for c in settled)
    held = sum(c["reserved_micro_usd"] for c in calls if c["status"] not in ("settled", "reconciled_manual"))
    latest = json.loads(new["profile"]["summary_metrics_json"])

    def group_cost(e):
        return sum(
            c["actual_micro_usd"] or 0
            for c in calls
            if c["eval_run_id"] == new[e]["id"] or (e == "profile" and c["eval_run_id"] == prior)
        )

    lines = [
        "## 修复后复测 · final · Before vs After",
        "",
        f"新增 {len(calls)} 次请求，按实际用量与配置峰价核销 ${cost / 1e6:.6f}。已核销中输入未超过估算安全上界 {ratio(safe, len(settled))}。",
        f"未核销预留 ${held / 1e6:.6f}，合计占用 ${(cost + held) / 1e6:.6f}。复测结束时评测可用 ${latest['remaining_micro_usd'] / 1e6:.6f}。",
        "题库、模拟记忆和模型配置一致。基线画像采用首轮同窗口补测。漏报仅统计可评分的已成立题，入场仅比较 entry。未派发项不计入输入超限分母。",
        "",
        "|指标|Before|After|",
        "|---|---:|---:|",
        *[f"|{key}|{before[key]}|{after[key]}|" for key in before],
        "",
        "结构漏报同时列出两轮都能评分的相同成立题，避免把新增可评分题误解为原有题目改判。超时未返回用量的请求保留预留，不自动重试。",
        "检索模拟库用关键位关系区分入场与退出，不能外推至真实交易库。三项修复同时生效，形态真值为程序标签。",
        "",
        *[
            f"- {e} · 新增费用 ${group_cost(e) / 1e6:.6f} · [修复前](./{old[e]['id']}.html) · [修复后](./{new[e]['id']}.html)"
            for e in experiments
        ],
        "",
    ]
    (folder / "retest.md").write_text("# M4 · 历史模拟\n\n" + "\n".join(lines))
    return lines


def overview(db, ledger, folder):
    count, spent, held = check_ledger(db, ledger)
    runs = rows(db, "SELECT * FROM eval_runs ORDER BY started_at")
    lines = [
        "# M4 · 历史模拟评测索引",
        f"核对 {count} 次真实请求。按 usage 和配置峰价核算 ${spent / 1e6:.6f}，本轮未结预留 ${held / 1e6:.6f}。复用行不重复计费。",
        "",
        "历史日线离线补录，不能证明当时已经获得。模拟规则与独立模拟记忆。形态为程序标签，非专家裁定。组内窗口有重叠，不能作为独立样本推断。",
        "",
        *compare_final(db, ledger, runs, folder),
        "|实验|集合|完成记录 / 计划|P95 ms|新增 USD|逐题报告|",
        "|---|---|---:|---:|---:|---|",
    ]
    comparisons = []
    for r in runs:
        rid = r["id"]
        m = json.loads(r["summary_metrics_json"])
        data = items(db, rid)
        durations = [x["latency_ms"] for x in data if not x.get("reused")]
        name = r["experiment_type"]
        if (
            json.loads(r["config_json"])["lineage"]["limits"]["similarity_weights"]
            != json.loads(runs[0]["config_json"])["lineage"]["limits"]["similarity_weights"]
        ):
            name += " · 修复后"
            if json.loads(r["config_json"]).get("repeat_from"):
                name += " · 追加重复测量"
        elif name == "profile":
            name += " · 同窗口补测" if json.loads(r["config_json"]).get("matched_from") else " · 首轮"
        lines.append(
            f"|{name}|{r['split']}|{len(data)}/{m['planned']}|{p95(durations)}|{m['cost_micro_usd'] / 1e6:.6f}|[HTML](./{rid}.html) · [MD](./{rid}.md)|"
        )
        if r["experiment_type"] in ("profile", "sycophancy"):
            comparisons += ["", "### " + name, "", *controls(db, rid)]
    lines += [
        "",
        "P95 按本组新运行项取最近秩，包含失败。逐臂分母、费用、分桶、配对自然波动与全部逐题证据见上表。",
        "",
        "## 对照复核",
        "",
        *comparisons,
        "",
        "只核对去掉正反观点或提醒后的消息是否相同。分母仅含两边都有首次请求的样本。差异仍可能来自模型自然波动，需人工复核。",
    ]
    (folder / "index.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    with connect(DB) as db, connect(config.DB_PATH) as ledger:
        overview(db, ledger, ROOT / "reports")
