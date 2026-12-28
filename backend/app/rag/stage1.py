"""Optional blind-stage retrieval. Never pass a job, plan or tool transcript here."""

from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Literal

from app import telemetry

from .embeddings import EmbeddingProvider, LocalEmbeddingProvider
from .query import FEATURE_VERSION, build_query, extract_features
from .retriever import VERSION, Retriever
from .store import INDEX, digest

STATIC_IDS = ("PA-DB-004", "PA-WG-005", "PA-SB-001", "PA-CP-003", "PA-CE-021")


@dataclass(frozen=True)
class RagConfig:
    mode: Literal["auto", "off", "static", "hybrid_rrf", "hybrid_rerank", "oracle"] = (
        "auto"
    )
    top_k: int = 3
    index_path: Path = field(default_factory=lambda: INDEX)
    provider: EmbeddingProvider | None = None
    oracle_ids: tuple[str, ...] = ()
    rrf_k: int = 60
    rrf_pool: int | None = None
    threshold: float = 0.775


@lru_cache(maxsize=1)
def local_provider():
    return LocalEmbeddingProvider(local_files_only=True)


def retrieve(config: RagConfig | None, *, bars, swings):
    config = config or RagConfig()
    if config.mode != "auto":
        return _retrieve(config, bars, swings)
    # Automatic enrichment must never require a model download or prevent a blind review.
    try:
        return _retrieve(replace(config, mode="hybrid_rrf"), bars, swings)
    except Exception as exc:
        # Includes optional imports, incomplete model caches and incompatible index versions.
        telemetry.record("rag_fallback", error_type=type(exc).__name__)
        return [], None


def _retrieve(config, bars, swings):
    if config.mode == "off" or not Path(config.index_path).is_file():
        return [], None
    if config.top_k < 1:
        raise ValueError("top_k must be positive")
    features = extract_features({"bars": bars, "swings": swings})
    query = build_query(features)
    dynamic = config.mode in ("hybrid_rrf", "hybrid_rerank")
    provider = config.provider
    if dynamic and provider is None:
        provider = local_provider()
    with Retriever(provider, config.index_path) as ret:
        if dynamic:
            result = ret.search(
                query,
                config.mode,
                config.top_k,
                rrf_k=config.rrf_k,
                rrf_pool=config.rrf_pool,
                threshold=config.threshold,
            )
            hits = result.pop("hits")
        else:
            if config.mode not in ("static", "oracle"):
                raise ValueError("invalid Stage 1 retrieval mode")
            ids = STATIC_IDS if config.mode == "static" else config.oracle_ids
            hits = [
                dict(chunk_id=cid, rank=i, score=None, **ret.meta[cid])
                for i, cid in enumerate(dict.fromkeys(ids), 1)
                if i <= config.top_k and cid in ret.meta
            ]
            result = dict(
                corpus_version=ret.version,
                embedding_model_version=ret.model_version,
                retriever_version=VERSION,
                mode=config.mode,
                top_k=config.top_k,
                rrf_k=config.rrf_k,
                rrf_pool=config.rrf_pool,
                query_hash=digest(query),
            )
        cards = [ret.get_card(hit["chunk_id"]) for hit in hits]
    return cards, dict(
        **result,
        feature_version=FEATURE_VERSION,
        features=features,
        query=query,
        retrieved_chunks=hits,
    )
