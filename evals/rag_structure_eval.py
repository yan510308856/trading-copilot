"""Stage 1 only. Default to offline rehearsal. --report never issues a model request."""

import argparse
import asyncio
import json
import os
import sqlite3
from contextlib import closing
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory

from app.config import LIMITS, MODELS
from app.db.connection import connect, migrate
from app.db.records import digest, one, utc
from app.rag.stage1 import retrieve
from evals import rag_stage1_ablation as base
from evals.breakout_eval import ROOT, require

DB = ROOT.parent / "data/eval_rag_v12.sqlite3"
OUT = ROOT / "reports/rag_structure_eval"
RID = "rag_structure_v12"
CAP = 150_000
DATES = ("2026-01-22", "2026-01-26")


def apple():
    cached = json.loads((ROOT / "datasets/AAPL.json").read_text())["bars"]
    result = []
    for end in DATES:
        bars = [
            b
            for b in cached
            if b["timeframe"] == "D"
            and b["bar_status"] == "final"
            and b["trade_date"] <= end
        ][-60:]
        require(len(bars) == 60 and bars[-1]["trade_date"] == end, "AAPL window")
        result.append(
            dict(
                id="AAPL-" + end,
                symbol="AAPL",
                window=bars,
                cutoff_ts=bars[-1]["observed_at"],
                stratum="special",
            )
        )
    return result


def readonly(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def check_inputs(group):
    with readonly(base.DB) as previous:
        old = json.loads(
            one(previous, "SELECT config_json FROM eval_runs WHERE id=?", (base.RID,))[
                "config_json"
            ]
        )
        require(
            old["cases"] == digest(group[2:])
            and old["limits"] == LIMITS
            and old["model"] == MODELS["deepseek"],
            "baseline drift",
        )
    checks = {}
    for c in group:
        cards, audit = retrieve(None, **base.market(c))
        require(
            len(cards) == 3
            and audit["mode"] == "hybrid_rrf"
            and audit["rrf_pool"] is None,
            "automatic Top-3 unavailable",
        )
        ids = [v["chunk_id"] for v in cards]
        if c["stratum"] != "special":
            before = old["checks"][c["id"]]
            require(
                ids == before["v2"] and before["q2"] == audit["query"],
                "Phase 3 C retrieval drift",
            )
        checks[c["id"]] = {"v2": ids}
    return checks


def verify(records):
    for r in records.values():
        for attempt, audit in enumerate(r["audits"]):
            message = json.loads(audit["messages"][1]["content"])
            bars = message["market"]["recent_bars"]
            require(
                len(bars) == 60
                and audit["rag"]["mode"] == "hybrid_rrf"
                and (attempt or audit["kb_kept"] == 3),
                "lost evidence",
            )

            def check(x):
                if isinstance(x, dict):
                    if "bar_ref" in x:
                        bar = bars[int(x["record_id"][1:])]
                        require(
                            x["bar_ref"] == bar[0]
                            and x["record_id"] == bar[1]
                            and x["trade_date"] == bar[0].split("/")[-1]
                            and x["price"] in bar[2:6],
                            "wrong fact alias",
                        )
                    for v in x.values():
                        check(v)

            check(message["structure_facts"])


async def batch(path, group, checks, paid=False):
    require(not paid or path == DB, "isolated DB")
    require(
        LIMITS["max_repair_retries"] == 1
        and MODELS["deepseek"]["model_name"] == "deepseek-flash",
        "settings",
    )
    migrate(path)
    with connect(path) as db:
        # The 01-22 special and B03 have byte-identical inputs, but separate jobs and scores.
        unique = {(c["symbol"], c["cutoff_ts"]): c for c in group}
        require(
            len(unique) == 21
            and group[0]["window"]
            == next(c["window"] for c in group if c["id"] == "B03"),
            "AAPL overlap",
        )
        base.setup(db, list(unique.values()), checks, rid=RID, cap=CAP)
        for i in range(0, len(group), 2):
            errors = await asyncio.gather(
                *(
                    base.trial(db, c, "E", checks[c["id"]], None, paid, None, rid=RID)
                    for c in group[i : i + 2]
                )
            )
            n, spent, held = (
                db.execute("""SELECT count(*),coalesce(sum(actual_micro_usd),0),
                coalesce(sum(reserved_micro_usd) FILTER(WHERE status!='settled'),0) FROM llm_calls""").fetchone()
            )
            print(
                "paid" if paid else "offline fixture",
                i + 2,
                "/22",
                n,
                "calls",
                spent,
                "settled",
                held,
                "held (microUSD)",
                flush=True,
            )
            require(
                spent + held <= CAP
                and all(e in (None, "failed_needs_manual") for e in errors),
                "stopped, inspect trials",
            )
        records = base.collect(db, group, checks, arm="E")
        verify(records)
        require(
            not db.execute(
                "SELECT 1 FROM review_stage_outputs WHERE stage!='stage1'"
            ).fetchone(),
            "stage leak",
        )
        db.execute(
            "UPDATE eval_runs SET status='completed',finished_at=? WHERE id=?",
            (utc(), RID),
        )
        print(
            "max estimated input",
            max(
                a["estimated_input_tokens"]
                for r in records.values()
                for a in r["audits"]
            ),
        )


def run(paid=False):
    if paid:
        require(not DB.exists(), "refuse to overwrite or repeat the paid batch")
    group = apple() + base.cases()
    checks = check_inputs(group)
    with TemporaryDirectory() as tmp:
        asyncio.run(batch(Path(tmp) / "offline.sqlite3", group, checks))
    if paid:
        if not os.getenv("DEEPSEEK_API_KEY"):
            for line in (ROOT.parent / ".env").read_text().splitlines():
                if line.startswith("DEEPSEEK_API_KEY="):
                    os.environ["DEEPSEEK_API_KEY"] = (
                        line.partition("=")[2].strip().strip("\"'")
                    )
        base.ModelAdapter().check("deepseek")
        DB.touch(exist_ok=False)
        asyncio.run(batch(DB, group, checks, True))


def records():
    group = base.cases()
    special = apple()
    with readonly(base.DB) as db:
        old = json.loads(
            one(db, "SELECT config_json FROM eval_runs WHERE id=?", (base.RID,))[
                "config_json"
            ]
        )
        require(old["cases"] == digest(group), "different subset")
        before = base.collect(db, group, old["checks"])
    with readonly(DB) as db:
        run = one(db, "SELECT * FROM eval_runs WHERE id=?", (RID,))
        require(run["status"] == "completed", "incomplete run")
        checks = json.loads(run["config_json"])["checks"]
        after = base.collect(db, special + group, checks, arm="E")
        verify(after)
        for r in after.values():
            jid = one(db, "SELECT job_id FROM trials WHERE case_id=?", (r["case"],))[
                "job_id"
            ]
            r["last"] = json.loads(
                one(
                    db,
                    "SELECT raw_output_json FROM review_stage_outputs WHERE job_id=? ORDER BY seq_no DESC LIMIT 1",
                    (jid,),
                )["raw_output_json"]
            )
        for r in after.values():
            for a in r["audits"]:
                require(
                    [h["chunk_id"] for h in a["rag"]["retrieved_chunks"]]
                    == checks[r["case"]]["v2"],
                    "rag drift",
                )
        require(
            sum(len(r["calls"]) for r in after.values())
            == db.execute("SELECT count(*) FROM llm_calls").fetchone()[0],
            "orphan call",
        )
    return run, group, before | after


def interval_audit(group, data, arm, key):
    """Same chronological and maximum tests applied post hoc to all arms."""
    wrong = []
    tested = 0
    for c in group:
        r = data[c["id"], arm]
        out = r[key]
        if not isinstance(out, dict) or not isinstance(out.get("pattern"), dict):
            continue
        components = {p["label"]: p for p in out["pattern"].get("components", [])}
        labels = ("first_low", "neckline_high", "second_low")
        if not all(k in components for k in labels):
            continue
        bars = c["window"]
        refs = {c["symbol"] + "/D/" + b["trade_date"]: i for i, b in enumerate(bars)}
        refs.update({f"b{i}": i for i in range(len(bars))})
        i, j, k = (refs.get(components[x]["bar_ref"]) for x in labels)
        if None in (i, j, k) or not i < j < k:
            continue
        maximum = max(D(str(b["high_price"])) for b in bars[i + 1 : k])
        tested += 1
        if (
            D(components["neckline_high"]["price"]) != maximum
            or D(str(bars[j]["high_price"])) != maximum
        ):
            wrong.append(c["id"])
    return base.frac(len(wrong), tested), wrong


def apple_detail(lines, r):
    data = json.loads(r["audits"][0]["messages"][1]["content"])
    f = data["structure_facts"]
    w = f["three_push_wedge_candidate"]
    s = f["latest_signal_bar"]
    db = f["double_bottom_candidate"]
    lines.extend(
        [
            f"### {r['case']}",
            "",
            f"三推 {w['recency_status']}，距第三推 {w['bars_since_push_3']} 根。相邻低点下移 {float(w['lower_extensions'][0]):.2f} 和 {float(w['lower_extensions'][1]):.2f}，收窄标记 {w['extensions_narrowing']}。最近两低差 {db['low_gap_pct']}%，严格区间最高 {db['exact_neckline']['trade_date']} 的 {db['exact_neckline']['price']}，后峰 {db['post_second_low_peak']['price']}。",
            "",
            f"最新日线 {s['bar_status']}，{s['body_direction']}，实体 {s['body_ratio']:.2%}，下影 {s['lower_wick_ratio']:.2%}，收盘位置 {s['close_position_pct']}%，站上前日高点 {s['close_above_prior_high']}。EMA20 为 {s['ema20']}，偏离 {s['ema20_deviation_pct']}%，量比 {s['volume_ratio_20d']}，反转信号 {s['reversal_signal_present']}。",
            "",
            "首答 Top-3 按顺序为 "
            + "、".join(
                x["chunk_id"] + " " + x["title"] for x in data["knowledge_cards"]
            )
            + "。各次实际保留 "
            + " → ".join(str(a["kb_kept"]) for a in r["audits"])
            + " 张。",
            "",
        ]
    )
    trimmed = [cid for a in r["audits"] for cid in a["rag"]["trimmed_chunk_ids"]]
    if trimmed:
        lines.extend(["纠错时裁掉 " + "、".join(trimmed) + "。", ""])
    out = r["quote"] if r["valid"] else r["last"]
    p = out["pattern"]
    points = {x["label"]: x for x in p["components"]}
    lines.append(
        f"首答 {base.names(r['first'])}，有效结果 {base.names(r['final'])}。最后一次原始响应 {base.names(base.pattern(out))}。校验记录 {', '.join(r['errors']) or '通过'}。"
    )
    base.table(
        lines,
        ["组件", "程序日期", "别名", "精确价格", "模型末答取点", "模型价格"],
        [
            [
                k,
                x["trade_date"],
                x["record_id"],
                x["price"],
                points.get(k, {}).get("bar_ref", "未标注"),
                points.get(k, {}).get("price", "—"),
            ]
            for k, x in [
                *(
                    (v, w[v])
                    for v in ("push_1", "bounce_1", "push_2", "bounce_2", "push_3")
                ),
                ("breakout_or_reversal_bar", s),
            ]
        ],
    )
    lines.extend(
        [
            "以下是模型最后一次原始响应中的文字。"
            + ("该次通过校验。" if r["valid"] else "该次未通过校验，不是可发布结论。"),
            "",
        ]
    )
    trend = out.get("trend_context") or p.get("trend_context", {})
    lines.extend(
        [
            "趋势原话 · " + trend.get("summary", "—"),
            "",
            "关键位原话 · " + p["key_level_behavior"],
            "",
        ]
    )
    for k, label in [
        ("supporting_reasons", "支持"),
        ("counter_reasons", "反证"),
        ("data_gaps", "缺口"),
    ]:
        for item in p[k]:
            lines.extend(
                [label + " · " + (item["text"] if isinstance(item, dict) else item), ""]
            )


def write_report():
    from evals.breakout_eval import as_html
    from evals.rag_stage1_ablation import (
        metrics,
        frac,
        table,
        usd,
        score,
        paired,
        names,
    )

    run, g, data = records()
    arms = "ABCOE"
    special = [data[c["id"], "E"] for c in apple()]
    groups = {a: [data[c["id"], a] for c in g] for a in arms}
    all_new = special + groups["E"]
    m = {a: metrics(rs) for a, rs in groups.items()}
    total = metrics(all_new)
    lines = [
        "# Stage 1 结构事实与默认混合检索复测",
        "",
        f"{run['started_at']} 至 {run['finished_at']}（UTC）。本轮仅 DeepSeek Flash、Fixed、Stage 1、温度 0，每题至多一次定向纠错。合计 {total['calls']} 次，按实际 usage 和本地峰价核销 {usd(total['spent'])}，未结 {usd(total['held'])}，剩余 {usd(CAP - total['spent'] - total['held'])}。",
        "",
        "A/B/C/O 取自 Phase 3 独立实验库，仅只读复算。E 使用同一 20 题、同一三条规则、相同 60 根日线及 C 的全量 RRF Top-3。AAPL 两次专项另外计费、不计入 20 题。1 月 22 日专项与 B03 同窗、独立派发。两轮不同批次，同时改变了程序事实、提示词和后置校验，无法单独归因。",
        "",
        "## AAPL 两个截点",
        "",
        "b0 至 b59 是各自窗口内的别名。收盘信号独立于结构成立和后续跟随。1 月 23 日的低点截至 26 日右侧仅一根日线，不计入确认拐点。",
        "",
    ]
    if run["started_at"] == "2026-12-24T13:46:13.371148Z":
        lines[6:6] = [
            "## 本批复核结论",
            "",
            "1 月 26 日识别出三推楔形底候选和反转信号，未确认反转。1 月 22 日两次原始回答也选了三推，但都把 trend_context 放错层级。另一个同窗任务 B03 的首答消息哈希相同，直接通过。专项仍按失败计。",
            "",
            "与 C 对比，E 在共同有效的 13 道阳性题中由 3 题增至 7 题，4 道共同有效阴性题的误报从 3 题降至 0 题。时序及其他引用错误均归零。E 三次过期拦截发生在 B13、B27、B33，前两道丢失首答积极命中，B33 纠错后仍失败。过期阈值有代价。",
            "",
            "E 的 8 个有效完整区间都通过最高价复算。正式引用 PA-DB-004 的三题中，B27、B23 缺完整组件，仅 B19 可复算。B13 的 4 月 21 日尚未确认成低点，程序单列 4 月 7 日至最新日之间的最高价。模型末答提到了 4 月 14 日的 161.72，最终状态为 unclear。",
            "",
            "自由文本仍有错误。1 月 26 日模型把 288.62 写在 12 月 24 日，冻结日线显示该价在 12 月 3 日，12 月 24 日最高仅 275.43。其缺口说明还忽略了输入的 EMA20 和量比。收盘从 243.42 反弹至 255.41，已经收复从 261.82 下跌幅度的约 65.2%，仍低于 261.82。",
            "",
        ]
    for r in special:
        apple_detail(lines, r)
    lines.extend(
        [
            "## 同口径对照",
            "",
            "A 仅三条规则，B 固定卡，C 自动 Top-3，O 预选卡，E 结构事实加默认自动 Top-3。首答、最终通过按任务计。错误按各次被拒响应中首个校验错误计，重复纠错会重复计数。旧版未拦截的区间错误另作同口径离线复算。",
        ]
    )
    table(
        lines,
        [
            "组",
            "首答通过",
            "最终通过",
            "纠错",
            "纠错成功",
            "时序",
            "其他引用",
            "精确颈线拦截",
            "过期",
            "趋势层级",
            "其余错误",
        ],
        [
            [
                a,
                x["first"],
                x["final"],
                x["retry"],
                x["repaired"],
                *[x["errors"][k] for k in ("chronology", "other_ref")],
                x["errors"]["exact_neckline"] if a == "E" else "未启用",
                x["errors"]["stale"] if a == "E" else "未启用",
                x["errors"]["trend_context"],
                sum(
                    n
                    for k, n in x["errors"].items()
                    if k
                    not in (
                        "chronology",
                        "other_ref",
                        "exact_neckline",
                        "stale",
                        "trend_context",
                    )
                ),
            ]
            for a, x in m.items()
        ],
    )
    lines.extend(
        [
            "积极命中要求类型正确且为 candidate 或 formed。首答只看可解析名称和状态，有效取通过校验的结果。三类分列依次给出类型命中与积极命中。阴性误报按任意积极状态统计，缺失不计正确拒绝。"
        ]
    )
    table(
        lines,
        [
            "组",
            "口径",
            "阳性类型",
            "阳性积极",
            "积极/全部阳性",
            "双底",
            "三推",
            "支撑位",
            "双底占比",
            "阴性误报",
            "阴性缺失",
        ],
        [
            [a, label, *score(groups[a], key)]
            for a in arms
            for key, label in (("first", "首答"), ("final", "有效"))
        ],
    )
    table(
        lines,
        ["配对", "共同有效阳性", "E 积极", "历史组积极", "新增", "丢失"],
        [paired(data, g, "E", a) for a in "ABCO"],
    )
    lines.append(
        "全组复算只评有三项完整日线组件且时序正确的结果。核对所引日期的最高价与模型所报价格是否均等于两低之间的最大值。PA-DB-004 另限正式引用该卡的有效输出。无分母记 N/A。"
    )

    def neck(arms):
        audit = base.audit_necklines(g, data, arms)
        return frac(
            sum(r[-1] == "符合" for r in audit), sum(r[-1] != "组件不全" for r in audit)
        )

    table(
        lines,
        ["组", "首答区间错误", "有效区间错误", "有效错误题号", "DB-004 有效复算正确"],
        [
            [
                a,
                interval_audit(g, data, a, "raw")[0],
                interval_audit(g, data, a, "valid")[0],
                ", ".join(interval_audit(g, data, a, "valid")[1]) or "—",
                neck(a),
            ]
            for a in arms
        ],
    )
    lines.append(
        f"Phase 3 全部含 D 差异任务的 DB-004 复算正确率 {neck('ABCOD')}，本轮 E 为 {neck('E')}。分母是有完整组件的引用实例，不是配对题数。"
    )
    lines.extend(
        [
            "",
            "## 5 道阴性对照原话",
            "",
            "各组列出首答与有效结论。逐字摘录通过校验的原始响应的关键位字段。若未通过则展示首答原话，并保留失败标记。",
        ]
    )
    for c in g:
        if c["stratum"] != "control":
            continue
        lines.extend(["", f"### {c['id']} · {c['symbol']} · {c['cutoff_ts'][:10]}", ""])
        for a in arms:
            r = data[c["id"], a]
            lines.extend(
                [
                    f"{a} · {names(r['first'])} → {names(r['final'])} · "
                    + ("有效" if r["valid"] else "失败，首答摘录"),
                    "",
                    "“" + r["quote"]["pattern"]["key_level_behavior"] + "”",
                    "",
                ]
            )
    lines.extend(
        [
            "## 资源与校验",
            "",
            "P95 为任务耗时最近秩，包含纠错。金额按缓存命中及模型用量核算，未经供应商账单核对。历史组金额不计入本次上限。合法率核对卡片 ID 与实际注入正文哈希，不代表应用正确。",
        ]
    )
    table(
        lines,
        [
            "组",
            "调用",
            "60根保留",
            "卡片保留/裁剪",
            "合法引用",
            "引用率",
            "输入均值",
            "核销",
            "未结",
            "P95 秒",
        ],
        [
            [
                a,
                x["calls"],
                x["bars"],
                f"{x['kept']} / {x['trimmed']}",
                x["legal"],
                x["cited"],
                x["tokens"],
                usd(x["spent"]),
                usd(x["held"]),
                f"{x['p95']:.3f}",
            ]
            for a, x in [
                *m.items(),
                ("AAPL 专项", metrics(special)),
                ("本轮合计", total),
            ]
        ],
    )
    lines.extend(["## 20 题逐题明细", ""])
    table(
        lines,
        [
            "题号",
            "标的",
            "分层",
            "E 首答",
            "E 有效",
            "逐次错误",
            "正式引用",
            "调用",
            "耗时秒",
        ],
        [
            [
                c["id"],
                c["symbol"],
                c["stratum"],
                names(r["first"]),
                names(r["final"]),
                ", ".join(r["errors"]) or "—",
                ", ".join(r["cites"]) or "—",
                len(r["calls"]),
                f"{r['seconds']:.3f}",
            ]
            for c, r in zip(g, groups["E"], strict=True)
        ],
    )
    lines.extend(
        [
            "## 口径与局限",
            "",
            "超过 15 根，或低点后涨至少 12%、后峰高于最新日高且收盘自峰回撤至少 7%，标为历史背景。额外标出低点相差不超过 3.5% 的一对过期锚点。三推使用连续下降的三个确认低点，独立反弹峰须严格位于相邻低点之间且高于两端日高。支撑接近按上方 1.5% 内、期间未收破取最近确认低点。",
            "",
            "信号仅在最终阳线判断。强实体占振幅至少 55%、收在上四分位且高于前日高点，或下影至少 40%、收盘位置至少 65% 且下探前日低点。EMA20 用窗口前 20 收盘均值初始化，量比以之前 20 日均量为分母。均为工程启发式，非独立验证的交易规则。",
            "",
            "历史补录只验证观察时间与冻结版本。原题库按事后涨跌筛选，机械分层不是人工真值。模型可能合理识别其他候选。样本仅 10 只股票，旧窗口已用于定位问题；改善不等于样本外收益或交易建议。",
        ]
    )
    OUT.with_suffix(".md").write_text("\n".join(lines) + "\n")
    OUT.with_suffix(".html").write_text(
        as_html(lines).replace("PA 形态识别 · 专项评测", "结构事实与默认混合检索")
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--paid", action="store_true")
    mode.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if not args.report:
        run(args.paid)
    if args.paid or args.report:
        write_report()


if __name__ == "__main__":
    main()
