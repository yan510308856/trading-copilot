import sqlite3

import pytest
import numpy as np

from app.rag.embeddings import FakeEmbeddingProvider
from app.rag.retriever import Retriever, fuse, ranked, MODES
from app.rag.store import parse, build, digest, normalize, HEADINGS
from evals.rag_retrieval_eval import load_queries, metrics, tune, ratio


def card(i, word):
    return f"""---
chunk_id: PA-UT-{i:03}
title: {word}
pattern: general
category: {"counterexample" if i == 4 else "positive"}
market_regime: range
version: 1
---
""" + "\n".join(f"## {h}\n" + (word + " ") * 20 for h in HEADINGS)


@pytest.fixture
def source(tmp_path):
    (tmp_path / "a.md").write_text(
        "\n".join(
            card(i, w)
            for i, w in enumerate(["rallies", "cloud", "break", "weak", "slope"], 1)
        )
    )
    return tmp_path


@pytest.fixture
def ret(source):
    provider = FakeEmbeddingProvider()
    path = source / "test.sqlite3"
    stats = build(provider, path, source)
    with Retriever(provider, path) as r:
        assert stats["cards"] == 5 and stats["pairs"] == 10 and stats["words"] == 500
        assert stats["corpus_version"] == r.version
        yield r


def test_corpus_and_gold():
    cards = parse()
    assert 125 <= len(cards) <= 145
    rows = load_queries({c["chunk_id"]: c for c in cards})
    assert sum(q["split"] == "test" for q in rows) == 40
    with pytest.raises(ValueError, match="dev"):
        tune(None, rows[-20:])


@pytest.mark.parametrize(
    "old,new",
    [
        ("PA-UT-002", "PA-UT-001"),
        ("pattern: general", "pattern: missing"),
        ("category: positive", "category: invalid"),
        ("version: 1", "version: true"),
        ("market_regime: range", ""),
        ("## Failure Clue", "## Unknown"),
        ("cloud " * 20, "cloud"),
    ],
)
def test_invalid_card(source, old, new):
    f = source / "a.md"
    f.write_text(f.read_text().replace(old, new))
    with pytest.raises(ValueError):
        parse(source)


def test_near_duplicate_preserves_index(source, ret):
    (source / "extra.md").write_text(card(6, "weak"))
    with pytest.raises(ValueError, match="PA-UT-004"):
        build(ret.provider, source / "test.sqlite3", source)
    assert ret.db.execute("select count(*) from pa_cards").fetchone() == (5,)


def test_bm25_and_cosine(ret):
    assert ret.search('rally " OR (*)', "bm25")["hits"][0]["chunk_id"] == "PA-UT-001"
    assert not ret.search("!!!", "bm25")["hits"]
    hit = ret.search("cloud cloud weak", "dense", 1)["hits"][0]
    assert hit["score"] == pytest.approx(2 / np.sqrt(5))
    assert hit["chunk_id"] == "PA-UT-002"
    with pytest.raises(ValueError):
        normalize([0, 0])


def test_fusion_and_tie():
    scores = fuse(["z", "b"], ["a", "b"], 60)
    assert scores["b"] == pytest.approx(2 / 62)
    assert ranked(scores) == ["b", "a", "z"]


def test_truncate_both_lists_before_fusion(ret):
    q = "rallies cloud cloud weak"
    first = [
        ret.search(q, mode, 1)["hits"][0]["chunk_id"] for mode in ("bm25", "dense")
    ]
    assert first[0] != first[1]
    assert len(ret.search(q, "hybrid_rrf", 5)["hits"]) == 5
    hits = ret.search(q, "hybrid_rrf", 5, rrf_pool=1)["hits"]
    assert [h["chunk_id"] for h in hits] == sorted(first)
    assert all(h["score"] == pytest.approx(1 / 61) for h in hits)


def test_atomic_index_replacement(source, ret, monkeypatch):
    path = source / "test.sqlite3"
    original = path.read_bytes()
    old = ret.get_card("PA-UT-001")
    assert digest(old["raw"]) == old["content_hash"]
    (source / "extra.md").write_text(card(6, "rain"))

    def fail(tmp, destination):
        assert tmp.parent == path.parent and destination == path and tmp.stat().st_size
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr("app.rag.store.os.replace", fail)
        with pytest.raises(OSError, match="interrupted"):
            build(ret.provider, path, source)
    assert original == path.read_bytes()
    assert not list(source.glob("test.sqlite3.*"))
    build(ret.provider, path, source)
    with pytest.raises(KeyError):
        ret.get_card("PA-UT-006")
    with Retriever(None, path) as updated:
        assert updated.version != ret.version
        assert updated.get_card("PA-UT-006")["title"] == "rain"
    with pytest.raises(sqlite3.ProgrammingError):
        updated.get_card("PA-UT-001")


@pytest.mark.parametrize("k", [1, 3, 5])
def test_quota_and_replay(ret, k):
    q = "rallies rallies rallies cloud cloud break break weak"
    base = ret.search(q, "hybrid_rrf", k)
    high = ret.search(q, "hybrid_rerank", k, threshold=0.95)
    assert high["hits"] == base["hits"] and high["inserted"] is None
    low = ret.search(q, "hybrid_rerank", k, threshold=0.1)
    if k == 1:
        assert low["hits"] == base["hits"]
    else:
        assert any(h["category"] == "counterexample" for h in low["hits"])
    assert low["inserted"] == ("PA-UT-004" if k == 3 else None)
    assert low == ret.search(q, "hybrid_rerank", k, threshold=0.1)
    assert low["query_hash"] == digest(q) and low["top_k"] == k and low["rrf_k"] == 60
    assert (
        low["embedding_model_version"] == ret.provider.model_version
        and low["retriever_version"]
    )
    for n, hit in enumerate(low["hits"], 1):
        assert hit["rank"] == n and len(hit["content_hash"]) == 64


@pytest.mark.parametrize("mode", MODES)
def test_rebuild(source, ret, mode):
    path = source / "rebuilt.sqlite3"
    build(ret.provider, path, source)
    with Retriever(ret.provider, path) as other:
        assert other.search("weak cloud", mode) == ret.search("weak cloud", mode)
    wrong = FakeEmbeddingProvider()
    wrong.model_version = "other"
    with pytest.raises(ValueError, match="version"):
        Retriever(wrong, path)


def test_metric_denominators(ret):
    q = dict(
        relevant_chunk_ids=["PA-UT-001", "PA-UT-005"], relevant_counterexample_ids=[]
    )
    runs = {k: ret.search("rallies", "bm25", k) for k in (1, 3, 5)}
    s = metrics(q, runs)
    assert (
        s["R3"] == 0.5
        and s["MRR"] == 1
        and s["NDCG"] == pytest.approx(1 / (1 + 1 / np.log2(3)))
    )
    assert ratio([s], "coverage") == "N/A" and ratio([s], "false_insert") == "0/1"
