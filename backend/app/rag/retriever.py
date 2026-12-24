"""Independent PA retrieval. A quota changes rank, not the original fusion score."""

import re
import sqlite3
from pathlib import Path

import numpy as np

from .store import INDEX, digest, normalize
from .embeddings import EmbeddingProvider

MODES = ("bm25", "dense", "hybrid_rrf", "hybrid_rerank")
VERSION = "pa-rrf-v3"
POOL = 20
STOP = set(
    "a an the it in to of on by from and as each than with is at its for or are was that but then has".split()
)


def ranked(scores):
    return sorted(scores, key=lambda cid: (-scores[cid], cid))


def fuse(lexical, dense, k):
    scores = {}
    for ranking in (lexical, dense):
        for rank, cid in enumerate(ranking, 1):
            scores[cid] = scores.get(cid, 0) + 1 / (k + rank)
    return scores


class Retriever:
    def __init__(self, provider: EmbeddingProvider | None, path=INDEX):
        self.provider = provider
        self.db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        rows = self.db.execute("""SELECT chunk_id,category,content_hash,corpus_version,embedding_model_version,vector
            FROM pa_cards ORDER BY chunk_id""").fetchall()
        if not rows or any(
            r[3:5] != rows[0][3:5]
            or (provider is not None and r[4] != provider.model_version)
            for r in rows
        ):
            self.db.close()
            raise ValueError("index version mismatch")
        self.version, self.model_version = rows[0][3:5]
        self.meta = {r[0]: dict(category=r[1], content_hash=r[2]) for r in rows}
        self.matrix = np.stack([np.frombuffer(r[5], dtype="<f4") for r in rows])

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def get_card(self, chunk_id):
        row = self.db.execute(
            "SELECT title, category, pattern, content_hash, raw FROM pa_cards WHERE chunk_id=?",
            (chunk_id,),
        ).fetchone()
        if row is None:
            raise KeyError(chunk_id)
        title, category, pattern, content_hash, raw = row
        if digest(raw) != content_hash:
            raise ValueError("knowledge card hash mismatch")
        return dict(
            chunk_id=chunk_id,
            title=title,
            category=category,
            pattern=pattern,
            content_hash=content_hash,
            raw=raw,
        )

    def close(self):
        self.db.close()

    def lexical(self, query):
        terms = sorted(set(re.findall("[a-z0-9]+", query.lower())) - STOP)
        if not terms:
            return {}
        expr = " OR ".join(f'"{term}"' for term in terms)
        return dict(
            self.db.execute(
                "SELECT chunk_id,-bm25(pa_fts) FROM pa_fts WHERE pa_fts MATCH ?",
                (expr,),
            )
        )

    def search(
        self,
        query,
        mode="hybrid_rrf",
        top_k=3,
        *,
        rrf_k=60,
        threshold=0.775,
        rrf_pool: int | None = None,
    ):
        if (
            mode not in MODES
            or top_k < 1
            or rrf_k < 1
            or (rrf_pool is not None and (type(rrf_pool) is not int or rrf_pool < 1))
            or not query.strip()
            or not -1 <= threshold <= 1
        ):
            raise ValueError("invalid retrieval parameters")
        lexical = self.lexical(query) if mode != "dense" else {}
        dense = {}
        if mode != "bm25":
            if self.provider is None:
                raise ValueError("dense search requires an embedding provider")
            cosine = self.matrix @ normalize(self.provider.embed_query(query))
            dense = dict(zip(self.meta, map(float, cosine), strict=True))
        scores = lexical if mode == "bm25" else dense
        if mode.startswith("hybrid"):
            scores = fuse(ranked(lexical)[:rrf_pool], ranked(dense)[:rrf_pool], rrf_k)
        order = ranked(scores)
        hits = order[:top_k]
        inserted = None

        def counter(cid):
            return self.meta[cid]["category"] == "counterexample"

        if (
            mode == "hybrid_rerank"
            and top_k >= 2
            and not any(counter(c) and dense[c] > threshold for c in hits)
        ):
            inserted = next(
                (c for c in order[:POOL] if counter(c) and dense[c] > threshold), None
            )
            if inserted:
                hits[-1] = inserted
        return dict(
            corpus_version=self.version,
            embedding_model_version=self.model_version,
            retriever_version="pa-rrf-v2" if rrf_pool == 20 else VERSION,
            rrf_pool=rrf_pool,
            query_hash=digest(query),
            mode=mode,
            rrf_k=rrf_k,
            top_k=top_k,
            threshold=threshold,
            pool=POOL,
            inserted=inserted,
            hits=[
                dict(
                    chunk_id=c,
                    **self.meta[c],
                    rank=i,
                    score=scores[c],
                    cosine=dense.get(c),
                )
                for i, c in enumerate(hits, 1)
            ],
        )
