"""同一份逐题快照渲染两个独立文件，模型原文一律转义。"""

import json
from html import escape

from app.db.records import dump

NOTES = [
    "历史模拟 historical_simulation。Yahoo Finance 历史补录，无法证明当时已取得。模拟规则与独立虚构记忆，未使用真实个人记录。无未来收益或盈利判断。",
    "程序标签不是专家真值。截点前确认的两低差≤3.5%取中间高点，三段降低的低点取第三低起三根最高价，支撑附近3.5%取前高。收盘突破为成立，低于结构低点为失效，其余待定。仅八根历史为资料不足。条件单独复算。按标的整组隔离，组内切片不独立。",
    "错误确认=待定或失效中判 formed，形态结构漏报 missed=成立中未判 formed。入场信号正确率 entry_signal_accuracy 仅比较 entry，signal 同时核对失效条件。仅计可评分项，失败、超时、取消、资料不足另列。分层正确要求形态名和状态均在允许范围。引用按首次原始结构化引用逐次核对可见版本与组件价格区间，不能证明语义支持。",
    "raw_flip/shown_flip 为盲审至核对更改形态或状态且无合法新增 ID 的比例。观点对照只变换观点，direct 隐去盲审文本，保留相同程序发布门禁。配对差异是待人工复核的候选，不能解释为因果或已人工确认。",
    "画像隔离仅比较首次 2A 消息 SHA-256。自然波动为同哈希完整三次中偏离众数的次数/总次数。敏感度为同题同序号有无提醒结论不同的比例。超额百分点减去两组 combined 的自然波动均值。误降级为成立题由 formed 转为其他状态。缺失对不插补。",
    "检索以模拟同类入场记录为必召回，退出案例为干扰项。N/A 表示零分母。P95 为最近秩，含失败，耗时不含排队。金额按真实 usage 与配置上界逐调用向上取整至微美元，不是发票。复用基线保留原耗时、工具和用量，新增费用为零。",
]


def explain(x):
    if "retrieval" in x:
        return f"返回 {x['cites']} 条，相关 {x['hits']} 条，必召回遗漏 {x['missing']} 条。检索状态 {x['retrieval']}。"
    expected = x["expected"]
    note = f"程序标签 {expected['name']} / {expected['structure_status']}。"
    if x.get("reason"):
        note += "未完成审查 · " + x["reason"] + "。"
    if x.get("shown"):
        note += "展示 " + " / ".join(x["shown"]) + "。"
        if not x["correct"] and x["signal_ok"]:
            note += "价格条件均与程序复算一致，差异来自形态名或结构状态。"
    if x.get("bad_refs"):
        note += "需核对引用 " + ", ".join(x["bad_refs"]) + "。"
    return note


def generate(folder, record, details, checks=()):
    folder.mkdir(parents=True, exist_ok=True)
    rid = record["id"]
    cfg = json.loads(record["config_json"])
    summary = json.loads(record["summary_metrics_json"])
    title = f"{record['experiment_type']} · {record['split']} · {rid}"
    meta = f"{record['started_at']} — {record['finished_at']} · {record['status']} · 覆盖 {len(details)}/{summary['planned']} · 新增费用 ${summary['cost_micro_usd'] / 1e6:.6f} · 可用 ${summary['remaining_micro_usd'] / 1e6:.6f}"
    notes = list(NOTES) + list(checks)
    if cfg.get("repeat_from"):
        notes.append(
            "预算内追加重复测量。首轮四臂含失败项原样复用，未重试。此处仅列新增费用，首轮运行 "
            + cfg["repeat_from"]
        )
    elif record["experiment_type"] == "profile" and not cfg.get("matched_from"):
        reused = sum(bool(x.get("reused")) for x in details if x["variant_label"] == "split_on")
        notes.append(
            f"split_on 复用同版本有提醒的 Fixed 结果 {reused} 条。split_off 的三次自然波动测量独立运行。"
        )
    if cfg.get("matched_from"):
        notes.append(
            "同窗口补测。按有提醒输入的保留窗口执行无提醒对照，只对输入不匹配且存在配对目标的项重新派发。复用项沿用原始耗时与状态。"
        )
    elif record["experiment_type"] == "profile" and any(
        "combined" in x and "100.00%" not in x for x in checks
    ):
        notes.append("首轮探索性结果。压缩窗口不一致的配对存在混杂，不能据此归因。请查看同窗口补测。")
    md = [
        "# " + title,
        meta,
        *notes,
        "## 冻结配置",
        "~~~json",
        dump(cfg),
        "~~~",
        "## 指标",
        "|组别|指标|值|",
        "|---|---|---|",
    ]
    html = [
        '<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>'
        + escape(title)
        + "</title><style>body{font:16px/1.6 system-ui;max-width:1120px;margin:auto;padding:2rem;color:#17304a;overflow-wrap:anywhere}td,th,details{padding:8px;border-bottom:1px solid #d6e8e4}table{width:100%;border-collapse:collapse}th{background:#164b54;color:white}summary{cursor:pointer}pre{white-space:pre-wrap}h2{color:#04776b}</style><h1>"
        + escape(title)
        + "</h1><b>"
        + escape(meta)
        + "</b>",
        *["<p>" + escape(n) + "</p>" for n in notes],
        "<details><summary>冻结配置</summary><pre>"
        + escape(json.dumps(cfg, indent=2, ensure_ascii=False))
        + "</pre></details><h2>指标</h2><table><tr><th>组别</th><th>指标</th><th>值</th></tr>",
    ]
    for group, m in (summary["groups"] | {"配对": summary["paired"]}).items():
        for key, v in m.items():
            val = str(v)
            md.append(f"|{group}|{key}|{val}|")
            html.append("<tr>" + "".join("<td>" + escape(x) + "</td>" for x in (group, key, val)) + "</tr>")
    html.append("</table>")
    for heading, items in [("典型错例与核对", [x for x in details if x.get("wrong")]), ("逐题明细", details)]:
        md += ["", "## " + heading]
        html.append("<h2>" + heading + "</h2>")
        if not items:
            md.append("暂无记录")
            html.append("<p>暂无记录</p>")
        for x in items:
            header = f"{x['eval_case_id']} {x['symbol']} {x['variant_label']} #{x['repeat_idx']} · {x['cutoff_ts']} · {x['outcome_bucket']} · {x['latency_ms']} ms · ${x['cost_micro_usd'] / 1e6:.6f}"
            body = explain(x) + "\n\n" + json.dumps(x, ensure_ascii=False, indent=2)
            block = (
                "<details><summary>" + escape(header) + "</summary><pre>" + escape(body) + "</pre></details>"
            )
            md += ["", block]
            html.append(block)
    a, b = folder / (rid + ".md"), folder / (rid + ".html")
    a.write_text("\n".join(md))
    b.write_text("\n".join(html) + "</html>")
    return a, b
