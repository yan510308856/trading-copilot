import asyncio
import sqlite3
import re
from collections import Counter

import pytest
from app.config import MODELS
from app.harness import budget
from app.rag.embeddings import FakeEmbeddingProvider
from app.rag.query import build_query, extract_features
from app.rag.retriever import Retriever
from app.rag.store import build
from evals import rag_stage1_ablation as phase


def test_frozen_subset():
    group = phase.cases()
    assert Counter(c["stratum"] for c in group) == dict.fromkeys(phase.KINDS, 5)
    assert set(Counter(c["symbol"] for c in group).values()) == {2}
    assert len({c["symbol"] for c in group}) == 10
    for c in group:
        assert not {"posthoc", "plan", "shape"} & c.keys()
        f = extract_features(phase.market(c))
        q = build_query(f)
        assert f["feature_version"] == "v2" and q == build_query(f)
        assert 3 <= len(q.split(". ")) <= 5
        assert not re.search(r"double.bottom|three.push|wedge|support.buy", q, re.I)


def test_phase3_trial_and_dedup(db, tmp_path):
    provider = FakeEmbeddingProvider()
    path = tmp_path / "pa.sqlite3"
    build(provider, path)
    group = phase.cases()[:2]
    with Retriever(provider, path) as ret:
        checks = phase.diagnose(group, ret)
    a, b = group
    checks[a["id"]]["D"] = checks[a["id"]]["v2"]
    checks[b["id"]]["D"] = ["different"]
    assert [c["id"] for c, arm in phase.schedule(group, checks) if arm == "D"] == [
        b["id"]
    ]
    phase.setup(db, group, checks)
    for arm in "ABCO":
        assert (
            asyncio.run(phase.trial(db, a, arm, checks[a["id"]], provider, False, path))
            is None
        )
    assert (
        list(db.execute("SELECT stage,validation_status FROM review_stage_outputs"))
        == [("stage1", "passed")] * 4
    )
    assert list(db.execute("SELECT DISTINCT purpose, ledger_type FROM llm_calls")) == [
        ("review_stage1", "eval")
    ]


def test_phase3_cap_before_http(db):
    c = phase.cases()[0]
    phase.setup(db, [c], {})
    jid = phase.create_job(db, c, "A")
    phase.jobs.transition(db, jid, "stage1")

    def reserve(purpose="review_stage1"):
        return budget.reserve(
            db,
            MODELS["deepseek"],
            100,
            1800,
            ledger_type="eval",
            purpose=purpose,
            job_id=jid,
            eval_run_id=phase.RID,
        )

    with pytest.raises(sqlite3.IntegrityError, match="phase3 cap or scope"):
        reserve("review_stage2a")
    cid = reserve()
    db.execute(
        "UPDATE llm_calls SET billing_month='2020-01',status='settled',actual_micro_usd=? WHERE call_id=?",
        (phase.CAP - 5000, cid),
    )
    with pytest.raises(sqlite3.IntegrityError, match="phase3 cap or scope"):
        reserve("repair_retry")
    assert db.execute("SELECT count(*) FROM llm_calls").fetchone()[0] == 1


def test_failed_output_not_a_correct_rejection():
    sample = [
        dict(first=("double_bottom", "candidate"), final=None, stratum="control"),
        dict(
            first=("unknown", "unclear"),
            final=("unknown", "unclear"),
            stratum="control",
        ),
        dict(first=("support_buy", "candidate"), final=None, stratum="support_buy"),
    ]
    assert phase.score(sample, "first")[-2:] == ["1/2", 0]
    result = phase.score(sample, "final")
    assert result[-2:] == ["0/1", 1]
    assert result[2] == "0/1" and result[1] == "N/A (0/0)"


def test_neckline_audit_rejects_middle_bar_below_maximum():
    data = [
        dict(trade_date=str(i), high_price=value)
        for i, value in enumerate([50, 18, 22, 51])
    ]
    pivots = [
        dict(label=name, bar_ref=f"A/D/{i}", price="18")
        for i, name in [(0, "first_low"), (1, "neckline_high"), (3, "second_low")]
    ]
    records = {
        ("case", "B"): dict(
            cites=["PA-DB-004"], valid={"pattern": {"components": pivots}}
        )
    }
    group = [dict(id="case", window=data)]
    assert phase.audit_necklines(group, records)[0][-1] == "不符"
    pivots[1].update(bar_ref="A/D/2", price="22")
    assert phase.audit_necklines(group, records)[0][-1] == "符合"
