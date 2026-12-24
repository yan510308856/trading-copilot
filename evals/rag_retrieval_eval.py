"""python -m evals.rag_retrieval_eval --split dev, then --split test"""

import argparse
import html
import json
import math
import re
from contextlib import closing
from statistics import mean
from time import perf_counter_ns

from app.config import ROOT, LIMITS
from app.rag.embeddings import LocalEmbeddingProvider
from app.rag.retriever import Retriever, MODES
from app.rag.store import build, digest

QUERIES = ROOT / "evals/datasets/pa_retrieval_queries.json"
OUT = ROOT / "evals/reports/rag_retrieval_eval"
LOCK = ROOT / "evals/rag_threshold.json"
VERSION = "pa-rrf-v2"  # Frozen Phase 2 experiment uses explicit depth 20.
GRID = (
    0.5,
    0.55,
    0.6,
    0.625,
    0.65,
    0.675,
    0.7,
    0.725,
    0.75,
    0.775,
    0.8,
    0.825,
    0.85,
    0.9,
    1.0,
)
KS = (1, 3, 5)


def load_queries(meta):
    rows = json.loads(QUERIES.read_text())
    if (
        len(rows) != 60
        or sum(r["split"] == "dev" for r in rows) != 20
        or sum(r["split"] == "test" for r in rows) != 40
    ):
        raise ValueError("expected 20 dev and 40 test")
    for field in ("id", "query"):
        if len({r[field].lower().strip() for r in rows}) != len(rows):
            raise ValueError("duplicate query or id")
    for r in rows:
        ids = set(r["relevant_chunk_ids"])
        if (
            not ids
            or not ids <= meta.keys()
            or set(r["relevant_counterexample_ids"])
            != {c for c in ids if meta[c]["category"] == "counterexample"}
            or re.search(
                r"double.bottom|wedge|support.buy|bull.flag|bear.flag|three.push|PA-",
                r["query"],
                re.I,
            )
        ):
            raise ValueError(r["id"])
    return rows


def metrics(q, runs):
    gold = set(q["relevant_chunk_ids"])
    ce = set(q["relevant_counterexample_ids"])
    hits = {k: [h["chunk_id"] for h in runs[k]["hits"]] for k in KS}
    relevant = [i for i, c in enumerate(hits[5], 1) if c in gold]

    def dcg(ranks):
        return sum(1 / math.log2(i + 1) for i in ranks)

    return dict(
        **{f"R{k}": len(gold.intersection(hits[k])) / len(gold) for k in KS},
        MRR=1 / relevant[0] if relevant else 0,
        NDCG=dcg(relevant) / dcg(range(1, min(5, len(gold)) + 1)),
        coverage=int(bool(ce.intersection(hits[3]))) if ce else None,
        exposure=None
        if ce
        else int(any(h["category"] == "counterexample" for h in runs[3]["hits"])),
        false_insert=None if ce else int(bool(runs[3]["inserted"])),
    )


def tune(ret, dev):
    if len(dev) != 20 or any(q["split"] != "dev" for q in dev):
        raise ValueError("only dev can calibrate")
    results = []
    for t in GRID:
        covered = wrong = 0
        recalls = []
        for q in dev:
            r = ret.search(q["query"], "hybrid_rerank", 3, threshold=t, rrf_pool=20)
            ids = {h["chunk_id"] for h in r["hits"]}
            ce = set(q["relevant_counterexample_ids"])
            covered += bool(ids & ce)
            wrong += bool(r["inserted"] and r["inserted"] not in ce)
            recalls.append(
                len(ids.intersection(q["relevant_chunk_ids"]))
                / len(q["relevant_chunk_ids"])
            )
        results.append(
            dict(threshold=t, covered=covered, wrong=wrong, recall=mean(recalls))
        )
    best = max(
        results,
        key=lambda r: (2 * r["covered"] - r["wrong"], r["recall"], -r["threshold"]),
    )
    return dict(threshold=best["threshold"], grid=results)


def run(ret, test, t):
    records = {mode: [] for mode in MODES}
    for i, q in enumerate(test):
        for mode in MODES[i % 4 :] + MODES[: i % 4]:
            runs = {}
            times = []
            for k in KS:
                start = perf_counter_ns()
                runs[k] = ret.search(q["query"], mode, k, threshold=t, rrf_pool=20)
                times.append((perf_counter_ns() - start) / 1e6)
            records[mode].append(
                dict(id=q["id"], runs=runs, ms=times, **metrics(q, runs))
            )
    return records


def ratio(rows, key):
    values = [x[key] for x in rows if x[key] is not None]
    return f"{sum(values)}/{len(values)}" if values else "N/A"


def report(records, queries, lock, stats, meta):
    header = "Mode | Recall@1 | Recall@3 | Recall@5 | MRR@5 | NDCG@5 | CE coverage@3 | CE exposure@3 | False insert@3 | P95 ms (1/3/5)"
    lines = [
        "# PA retrieval ablation · 40 held-out descriptions",
        "",
        "125 original English cards. Judgments were written with the corpus, not independently annotated. These are synthetic descriptions, not trading outcomes or a test of the reviewing model.",
        "",
        header,
        " | ".join(["---"] * 10),
    ]
    for i, (mode, rows) in enumerate(records.items()):
        lat = "/".join(
            f"{sorted(x['ms'][j] for x in rows)[math.ceil(0.95 * len(rows)) - 1]:.3f}"
            for j in range(3)
        )
        lines.append(
            " | ".join(
                [
                    f"R{i} {mode}",
                    *[
                        f"{mean(x[k] for x in rows):.4f}"
                        for k in ("R1", "R3", "R5", "MRR", "NDCG")
                    ],
                    *[ratio(rows, k) for k in ("coverage", "exposure", "false_insert")],
                    lat,
                ]
            )
        )
    promotions = [
        sum(bool(x["runs"][k]["inserted"]) for x in records["hybrid_rerank"])
        for k in KS
    ]
    lines += [
        "",
        "## Quota activity",
        "",
        f"Post-fusion substitutions at K = 1, 3 and 5 occurred on {promotions[0]}, {promotions[1]} and {promotions[2]} of {len(queries)} queries respectively.",
        "With zero substitutions the reranker simply returns the fused ordering. Zero false promotions in that case gives no evidence of improved discrimination."
        if not any(promotions)
        else "Compare coverage and off-target substitutions together.",
        "",
        "## Protocol",
        "",
        f"Corpus {stats['corpus_version']} · {stats['words']} body words · {stats['tokens']} estimated tokens vs {LIMITS['max_input_tokens']} budget. Maximum passage cosine {stats['max_cosine']:.6f} across {stats['pairs']} pairs.",
        lock["model"],
        f"Queries {lock['queries']} · {VERSION}. Each input to RRF is truncated to its top 20. At K=1 the quota is disabled. RRF sums reciprocal ranks with offset 60. R3 scans the first 20 fused candidates for the highest fused counterexample with cosine strictly above {lock['threshold']}. If none qualifies in the selected prefix, it replaces the last slot when available. K is run separately. A promoted card keeps its pre-quota score.",
        "On 20 dev queries maximize twice the number with a relevant counterexample at three minus all incorrect promotions at three. Break ties by macro recall at three, then lower threshold. Parameters and label file frozen before test. No threshold fitting on the 40 held-out rows.",
        "Recall averages the fraction of all labeled cards recovered per query, including labeled counterexamples. MRR uses the first relevant rank through five. Binary NDCG discounts by log2(rank + 1) against the ideal five. CE coverage counts queries with at least one labeled counterexample returned among those with such labels.",
        "On queries without a labeled counterexample, exposure counts any counterexample in the first three. False insert counts only quota promotions. Unlabeled cards may still be useful. Nearest-rank P95 over 40 single calls per K and mode, rotating mode order, resident CPU model and index, including query embedding where used, excluding startup. No paid calls.",
        "",
        "## Dev calibration",
        "",
        "Threshold | Covered | Incorrect promotions | Recall@3",
        "--- | --- | --- | ---",
    ]
    lines += [
        f"{x['threshold']} | {x['covered']} | {x['wrong']} | {x['recall']:.4f}"
        for x in lock["grid"]
    ]

    def names(row):
        return ", ".join(h["chunk_id"] for h in row["runs"][3]["hits"])

    lines += ["", "## Paired cases at three", ""]
    for title, a, b in [
        ("Fusion gain", "bm25", "hybrid_rrf"),
        ("Lexical advantage", "hybrid_rrf", "bm25"),
        ("Quota gain", "hybrid_rrf", "hybrid_rerank"),
        ("Quota loss", "hybrid_rerank", "hybrid_rrf"),
    ]:
        delta, i = max(
            (y["R3"] - x["R3"], -i)
            for i, (x, y) in enumerate(zip(records[a], records[b], strict=True))
        )
        if delta <= 0:
            lines.append(f"**{title}** No strict gain observed.")
            continue
        i = -i
        q = queries[i]
        x, y = records[a][i], records[b][i]
        added = [
            c for c in q["relevant_chunk_ids"] if c in names(y) and c not in names(x)
        ]
        detail = ", ".join(f"{c} ({meta[c]})" for c in added)
        lines += [
            f"**{title} · {q['id']}** {q['query']}",
            f"{a} [{names(x)}] → {b} [{names(y)}]. Gold gained {detail}. Recall {x['R3']:.2f} → {y['R3']:.2f}.",
            "",
        ]
    lines += ["", "## Where the rankings disagree", ""]
    for qid, card, reason in [
        (
            "Q43",
            "PA-SB-007",
            "Giving back half of an advance corresponds to a midpoint retracement. The reference card uses a different pair of prices.",
        ),
        (
            "Q32",
            "PA-WG-003",
            "The key observation is the return inside a projected lower boundary. A rising line or a reference to an earlier trough alone misses the overshoot.",
        ),
        (
            "Q23",
            "PA-DB-004",
            "The intervening high is 47. The later high of 43 is outside the interval. This is a chronology question even though the description contains no pattern label.",
        ),
    ]:
        idx = next(
            (
                i
                for i, q in enumerate(queries)
                if q["id"] == qid and card in q["relevant_chunk_ids"]
            ),
            None,
        )
        if idx is None:
            continue
        positions = [
            next(
                (
                    str(h["rank"])
                    for h in records[m][idx]["runs"][5]["hits"]
                    if h["chunk_id"] == card
                ),
                "miss",
            )
            for m in MODES
        ]
        lines += [
            f"{qid} · {card} · ranks R0/R1/R2/R3 within five = {' / '.join(positions)}. {reason}",
            "",
        ]
    lines += [
        "## Per-query audit",
        "",
        "ID | Gold | BM25@3 | Dense@3 | RRF@3 | Rerank@3 | Promoted",
        "--- | --- | --- | --- | --- | --- | ---",
    ]
    for i, q in enumerate(queries):
        lines.append(
            " | ".join(
                [
                    q["id"],
                    ", ".join(q["relevant_chunk_ids"]),
                    *[names(records[m][i]) for m in MODES],
                    records[MODES[-1]][i]["runs"][3]["inserted"] or "—",
                ]
            )
        )
    lines += [
        "",
        "Complete snapshots for each K are in data/pa_retrieval_runs.json after local reproduction.",
    ]
    rrf = records["hybrid_rrf"]
    q23 = next(row for row in rrf if row["id"] == "Q23")
    rank = next(
        (
            str(h["rank"])
            for h in q23["runs"][5]["hits"]
            if h["chunk_id"] == "PA-DB-004"
        ),
        "miss",
    )
    values = " | ".join(
        f"{mean(x[key] for x in rrf):.4f}" for key in ("R3", "R5", "MRR", "NDCG")
    )
    lines[2:2] = [
        "## RRF before and after input truncation",
        "",
        "R2 on the same 40 queries | Recall@3 | Recall@5 | MRR@5 | NDCG@5 | Q23 PA-DB-004 rank within five",
        "--- | --- | --- | --- | --- | ---",
        "Phase 1 · full lists | 0.5417 | 0.6417 | 0.6617 | 0.5724 | miss",
        f"Phase 2 · first 20 per list | {values} | {rank}",
        "",
        "The Phase 1 test results including Q23 were already known. This is a paired regression check on existing descriptions, not a fresh holdout or an evaluation of generated market queries.",
        "",
    ]
    return lines


def render(lines):
    parts = [
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>PA retrieval ablation</title><style>body{font:16px/1.6 system-ui;color:#173349;max-width:1280px;margin:4% auto;padding:0 3%;overflow-wrap:anywhere}table{font-size:14px;border-collapse:collapse;width:100%}th,td{padding:8px;text-align:left;border:1px solid #cddce3}th{background:#124b56;color:white}tr:nth-child(even){background:#edf6f7}h2{margin-top:2em}</style><body>'
    ]
    table = False
    for line in lines:
        if " | " in line:
            if line.startswith("---"):
                continue
            tag = "td" if table else "th"
            if not table:
                parts.append("<table>")
            parts.append(
                "<tr>"
                + "".join(
                    f"<{tag}>{html.escape(cell)}</{tag}>" for cell in line.split(" | ")
                )
                + "</tr>"
            )
            table = True
        else:
            if table:
                parts.append("</table>")
                table = False
            tag = (
                "h1"
                if line.startswith("# ")
                else "h2"
                if line.startswith("## ")
                else "p"
            )
            parts.append(
                f"<{tag}>"
                + html.escape(line.lstrip("# ").replace("**", ""))
                + f"</{tag}>"
            )
    return "\n".join(parts + ["</body></html>"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    split = parser.parse_args().split
    provider = LocalEmbeddingProvider()
    stats = build(provider)
    print(stats)
    with closing(Retriever(provider)) as ret:
        rows = load_queries(ret.meta)
        fingerprint = dict(
            queries=digest(QUERIES.read_text()),
            corpus=ret.version,
            model=provider.model_version,
            retriever=VERSION,
        )
        subset = [q for q in rows if q["split"] == split]
        if split == "dev":
            lock = {**fingerprint, **tune(ret, subset)}
            LOCK.write_text(json.dumps(lock, indent=2) + "\n")
            print(lock["grid"], "selected", lock["threshold"])
            return
        lock = json.loads(LOCK.read_text())
        if any(lock[k] != v for k, v in fingerprint.items()):
            raise ValueError("changed inputs; use matching dev lock")
        records = run(ret, subset, lock["threshold"])
        titles = dict(ret.db.execute("SELECT chunk_id,title FROM pa_cards"))
        lines = report(records, subset, lock, stats, titles)
        (ROOT / "data/pa_retrieval_runs.json").write_text(json.dumps(records, indent=2))
        OUT.with_suffix(".md").write_text("\n".join(lines) + "\n")
        OUT.with_suffix(".html").write_text(render(lines))
        print("\n".join(lines[:19]))


if __name__ == "__main__":
    main()
