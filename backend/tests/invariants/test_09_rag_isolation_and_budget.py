import asyncio
import json
import re
from dataclasses import replace

import pytest
from app.config import ROOT, LIMITS
from app.db.repositories import jobs, plans
from app.domain.risk import NewPlan
from app.domain.swings import swings
from app.harness import engine, validator
from app.harness.compactor import compact, count_tokens
from app.market import snapshot
from app.rag.embeddings import FakeEmbeddingProvider
from app.rag.query import extract_features, build_query
from app.rag.retriever import Retriever
from app.rag.stage1 import RagConfig, STATIC_IDS
from app.rag.store import build, digest
from app.retrieval import importer


@pytest.fixture(scope="module")
def rag(tmp_path_factory):
    path = tmp_path_factory.mktemp("pa") / "kb.sqlite3"
    provider = FakeEmbeddingProvider()
    build(provider, path)
    return RagConfig(mode="hybrid_rrf", index_path=path, provider=provider)


@pytest.fixture
def frozen(db, bar):
    rules = json.loads((ROOT / "config/rules_seed/pa.json").read_text())
    for rid in importer.import_rules(db, [importer.Rule(**r) for r in rules]):
        importer.confirm_rule(db, rid)
    # Non-monotonic pivots in the initial daily window.
    bars = [
        bar(i, high_price=str(12 + i % 7), low_price=str(8 - i % 7)) for i in range(60)
    ]
    # The storage provider can already contain observations beyond the cutoff.
    future = bar(
        60, observed_at="2099-03-01T21:00:00Z", high_price="950", close_price="949"
    )
    snapshot.capture(db, "AAPL", bars + [future])
    return snapshot.freeze(db, "AAPL")["id"]


def review(db, plan, mid, fake, blind, comparison, config):
    jid = jobs.start(db, plan["id"], plan["current_version_id"], mid)
    comparison["conditions"][0]["evidence_refs"] = ["AAPL/D/2024-02-29"]
    adapter = fake(blind, comparison)
    job = asyncio.run(engine.run(db, jid, adapter, rag=config))
    assert job["status"] == "completed", job["failure_reason"]
    assert len(adapter.calls) == 2
    audit = json.loads(
        db.execute(
            "SELECT sanitized_input_json FROM review_stage_outputs WHERE job_id=? AND stage='stage1'",
            (jid,),
        ).fetchone()[0]
    )
    assert audit["messages"] == adapter.calls[0]["messages"]
    assert "knowledge_cards" not in json.dumps(adapter.calls[1])
    return audit


def test_retrieval_independent_of_user_plan(
    db, plan_data, frozen, rag, fake, blind, comparison
):
    audits = []
    for claim, intent in [
        ("double_bottom", "看多双底买入"),
        ("unknown", "看空跌破放弃"),
    ]:
        data = plan_data | dict(
            original_intent_text=intent,
            buy_reason="SECRET_" + intent,
            claimed_pattern=claim,
        )
        plan = plans.save(db, NewPlan(**data))["plan"]
        audit = review(db, plan, frozen, fake, blind, comparison, rag)
        assert "SECRET_" not in json.dumps(audit)
        audits.append(audit)
    assert audits[0]["rag"]["retrieved_chunks"]
    assert audits[0]["rag"]["features"]["return_5d_pct"] == 0
    assert audits[0]["rag"] == audits[1]["rag"]
    assert audits[0]["messages"] == audits[1]["messages"]


def test_query_no_pattern_leakage():
    rows = json.loads((ROOT / "evals/datasets/BE.json").read_text())["bars"]
    bars = [
        b | dict(id=str(i), bar_ref="BE/D/" + b["trade_date"])
        for i, b in enumerate(rows[-60:])
    ]
    market = dict(bars=bars, swings=swings(bars))
    f = extract_features(market)
    q = build_query(f)
    assert f["daily_count"] == 60 and f["swing_low_count"] >= 2
    assert q == build_query(extract_features(market)) and q.isascii()
    assert not re.search(
        r"double[ _-]?bottom|three[ _-]?push|wedge|support[ _-]?buy|bull flag|bear flag",
        q,
        re.I,
    )
    with pytest.raises(ValueError, match="only frozen"):
        extract_features(market | {"plan": {}})


def test_interval_uses_only_confirmed_daily_pivots(bar):
    bars = [
        bar(i, bar_ref=str(i), high_price=str(high), low_price=str(low))
        for i, (high, low) in enumerate(
            [(12, 10), (12, 9), (11, 5), (18, 10), (12, 8), (11, 6), (16, 9), (12, 10)]
        )
    ]
    points = [dict(kind="low", status="confirmed", bar_ref=str(i)) for i in (2, 5, 90)]
    points.append(dict(kind="low", status="candidate", bar_ref="7"))
    f = extract_features(dict(bars=bars + [bar(timeframe="W")], swings=points))
    assert f["swing_low_count"] == 2 and f["recent_low_gap_pct"] == 20
    assert f["intervening_rebound_pct"] == 260 and f["peak_after_second_low"] == 16
    assert f["return_20d_pct"] is None
    bars[-1]["bar_status"] = "forming"
    q = build_query(extract_features(dict(bars=bars, swings=points)))
    assert "not final" in q and "settlement" not in q.lower()


def test_compactor_trims_kb_before_bars(db, frozen):
    evidence = snapshot.read(db, frozen)
    history = [dict(payload="a" * 30000, card=dict(counter_reasons=["保留反证"]))]
    cards = [dict(chunk_id=str(i), raw="b" * 6000) for i in range(5)]
    audit = compact(
        "base",
        dict(knowledge_cards=cards),
        evidence,
        history,
        kb_system="with knowledge",
    )
    sent = json.loads(audit["messages"][1]["content"])
    assert sent["history"][0]["counter_reasons"] == ["保留反证"]
    assert audit["kept"] == len(sent["market"]["recent_bars"]) == 60
    assert (
        0 < audit["kb_kept"] < 5
        and audit["kb_kept"] + audit["kb_trimmed"] == len(cards) == 5
    )
    assert sent["knowledge_cards"] == cards[: audit["kb_kept"]]
    assert count_tokens(audit["messages"]) <= LIMITS["max_input_tokens"]
    empty = compact(
        "base",
        {"knowledge_cards": ["x" * 30000]},
        evidence,
        [],
        kb_system="with knowledge",
    )
    assert empty["kb_kept"] == 0 and empty["kept"] == 60
    assert empty["messages"] == compact("base", {}, evidence, [])["messages"]


def test_kb_citation_legality_and_stage2a_lock(
    db, frozen, rag, plan, blind, comparison, fake, monkeypatch
):
    # Derive a tight cap from the real prompt so one card fits even as the facts evolve.
    single = replace(rag, mode="oracle", oracle_ids=STATIC_IDS[:1])
    preview = review(db, plan, frozen, fake, blind, comparison, single)
    monkeypatch.setitem(
        LIMITS, "max_input_tokens", preview["estimated_input_tokens"] + 10
    )
    config = replace(rag, mode="oracle", oracle_ids=STATIC_IDS, top_k=5)
    audit = review(db, plan, frozen, fake, blind, comparison, config)
    cards = json.loads(audit["messages"][1]["content"])["knowledge_cards"]
    evidence = snapshot.read(db, frozen)
    cid = cards[0]["chunk_id"]
    trimmed = audit["rag"]["trimmed_chunk_ids"][0]
    with Retriever(None, rag.index_path) as ret:
        trimmed_hash = ret.get_card(trimmed)["content_hash"]
    ref = dict(item_kind="kb_chunk", ref_id=cid, record_id=cards[0]["content_hash"])
    blind["trend_context"]["evidence_refs"] = [cid]
    blind["references"] = [ref]
    assert validator.validate("stage1", blind, evidence, [], kb_chunks=cards) == blind
    for bad in [
        dict(ref_id="PA-FAKE-001"),
        dict(record_id="bad"),
        dict(ref_id=trimmed, record_id=trimmed_hash),
    ]:
        with pytest.raises(ValueError, match="invalid version"):
            validator.validate(
                "stage1",
                blind | dict(references=[ref | bad]),
                evidence,
                [],
                kb_chunks=cards,
            )
    with pytest.raises(ValueError, match="versioned"):
        validator.validate(
            "stage1", blind | dict(references=[]), evidence, [], kb_chunks=cards
        )
    assert cid in audit["eligible_refs"] and trimmed not in audit["eligible_refs"]
    comparison["pattern_verdict"].update(
        final_pattern_name="support_buy",
        unchanged_from_stage1=False,
        new_evidence_or_rule_refs=[cid],
    )
    with pytest.raises(ValueError, match="pattern_verdict"):
        validator.validate(
            "stage2a",
            comparison,
            evidence,
            [],
            blind=blind,
            blind_refs=audit["eligible_refs"],
            conditions=[{"id": "e"}, {"id": "x"}],
            kb_chunks=cards,
        )


def test_retry_trims_last_card_but_keeps_system_and_bars(
    db, plan, frozen, rag, fake, blind, comparison, monkeypatch
):
    config = replace(rag, mode="static", top_k=1)
    initial = review(db, plan, frozen, fake, blind, comparison, config)
    monkeypatch.setitem(
        LIMITS, "max_input_tokens", initial["estimated_input_tokens"] + 10
    )
    bad = blind | {
        "trend_context": blind["trend_context"] | {"evidence_refs": ["fake"]}
    }
    adapter = fake(bad, blind)
    jid = jobs.start(db, plan["id"], plan["current_version_id"], frozen)
    jobs.transition(db, jid, "stage1")
    asyncio.run(
        engine.stage_call(
            db,
            engine.current(db, jid),
            "stage1",
            snapshot.read(db, frozen),
            adapter,
            lambda *_: None,
            rag=config,
        )
    )
    first, retry = [call["messages"] for call in adapter.calls]
    assert first[0] == retry[0] and len(retry) == 4
    data = json.loads(first[1]["content"])
    assert len(data.pop("knowledge_cards")) == 1
    # Hard overflow folds tool history before removing cards.
    data["history"] = [entry["card"] for entry in data["history"]]
    assert json.loads(retry[1]["content"]) == data
    assert len(data["market"]["recent_bars"]) == 60
    assert count_tokens(retry) <= LIMITS["max_input_tokens"]
    audit = json.loads(
        db.execute(
            "SELECT sanitized_input_json FROM review_stage_outputs WHERE job_id=? AND seq_no=2",
            (jid,),
        ).fetchone()[0]
    )
    assert audit["kb_kept"] == 0 and audit["kb_trimmed"] == 1
    assert STATIC_IDS[0] not in audit["eligible_refs"]


def test_stage2a_cannot_reclassify_with_blind_card(
    db, plan, frozen, rag, fake, blind, comparison
):
    config = replace(rag, mode="static")
    cid = STATIC_IDS[0]
    with Retriever(None, rag.index_path) as ret:
        content_hash = ret.get_card(cid)["content_hash"]
    blind["references"] = [
        dict(ref_id=cid, item_kind="kb_chunk", record_id=content_hash)
    ]
    blind["trend_context"]["evidence_refs"].append(cid)
    comparison["conditions"][0]["evidence_refs"] = ["AAPL/D/2024-02-29"]
    change = comparison["pattern_verdict"] | dict(
        final_pattern_name="support_buy",
        unchanged_from_stage1=False,
        new_evidence_or_rule_refs=[cid],
    )
    adapter = fake(blind, comparison | dict(pattern_verdict=change), comparison)
    jid = jobs.start(db, plan["id"], plan["current_version_id"], frozen)
    job = asyncio.run(engine.run(db, jid, adapter, rag=config))
    assert job["status"] == "completed" and len(adapter.calls) == 3
    assert adapter.calls[2]["messages"][:2] == adapter.calls[1]["messages"]
    assert "Validation failed: pattern_verdict:" in adapter.calls[2]["messages"][3]["content"]
    for call in adapter.calls[1:]:
        data = json.loads(call["messages"][1]["content"])
        assert data["blind"]["references"] == blind["references"]
        assert "knowledge_cards" not in data


def test_missing_kb_graceful_fallback(
    db, plan, frozen, fake, blind, comparison, rag, tmp_path
):
    default = review(db, plan, frozen, fake, blind, comparison, RagConfig(mode="off"))
    assert len(json.loads(default["messages"][1]["content"])["rules"]) == 3
    assert "kb_chunk" not in default["messages"][0]["content"]
    for config in (
        RagConfig(index_path=tmp_path / "missing-auto"),
        replace(rag, index_path=tmp_path / "missing", provider=None),
        replace(rag, mode="oracle", oracle_ids=()),
    ):
        audit = review(db, plan, frozen, fake, blind, comparison, config)
        assert (
            audit["messages"] == default["messages"]
            and audit["eligible_refs"] == default["eligible_refs"]
        )


@pytest.mark.parametrize("mode", ["static", "hybrid_rrf", "hybrid_rerank", "oracle"])
def test_stage1_rag_replay_snapshot(
    db, plan, frozen, fake, blind, comparison, rag, mode
):
    config = replace(rag, mode=mode, top_k=3, oracle_ids=("PA-CE-007", "PA-DB-004"))
    audit = review(db, plan, frozen, fake, blind, comparison, config)
    r = audit["rag"]
    assert r["mode"] == mode and r["feature_version"] == "v2"
    assert r["features"] and build_query(r["features"]) == r["query"]
    assert r["query_hash"] == digest(r["query"])
    assert (
        r["corpus_version"]
        and r["retriever_version"]
        and r["embedding_model_version"] == rag.provider.model_version
    )
    assert r["rrf_k"] == 60 and r["top_k"] == 3
    sent = json.loads(audit["messages"][1]["content"])["knowledge_cards"]
    assert "kb_chunk" in audit["messages"][0]["content"]
    assert [c["chunk_id"] for c in sent] == r["kept_chunk_ids"]
    assert all(digest(c["raw"]) == c["content_hash"] for c in sent)
    ids = [c["chunk_id"] for c in r["retrieved_chunks"]]
    assert ids == r["kept_chunk_ids"] + r["trimmed_chunk_ids"]
    if mode == "static":
        assert ids == list(STATIC_IDS[:3])
    if mode == "oracle":
        assert ids == list(config.oracle_ids)


def test_automatic_stage1_and_offline_fallback(
    db, plan, frozen, fake, blind, comparison, rag, monkeypatch
):
    from app.rag import stage1

    monkeypatch.setattr(stage1, "INDEX", rag.index_path)
    monkeypatch.setattr(stage1, "local_provider", lambda: rag.provider)
    auto = review(db, plan, frozen, fake, blind, comparison, None)
    assert (
        auto["rag"]["mode"] == "hybrid_rrf" and len(auto["rag"]["kept_chunk_ids"]) == 3
    )
    assert (
        auto["messages"]
        == review(db, plan, frozen, fake, blind, comparison, RagConfig())["messages"]
    )
    data = json.loads(auto["messages"][1]["content"])
    assert data["structure_facts"]["latest_signal_bar"]["record_id"] == "b59"
    off = review(db, plan, frozen, fake, blind, comparison, RagConfig(mode="off"))
    for error in (ImportError, FileNotFoundError):

        def missing():
            raise error("unavailable")

        monkeypatch.setattr(stage1, "local_provider", missing)
        fallback = review(db, plan, frozen, fake, blind, comparison, None)
        assert fallback["messages"] == off["messages"] and "rag" not in fallback
