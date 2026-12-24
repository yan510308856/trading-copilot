"""Only LocalEmbeddingProvider imports the optional ONNX stack."""

import hashlib
import re
from typing import Protocol

import numpy as np

from app.config import ROOT

MODEL = "BAAI/bge-small-en-v1.5"
REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
INSTRUCTION = "Represent this sentence for searching relevant passages: "


class EmbeddingProvider(Protocol):
    model_version: str

    def embed_query(self, text: str) -> np.ndarray: ...
    def embed_documents(self, texts: list[str]) -> np.ndarray: ...


class LocalEmbeddingProvider:
    def __init__(self, cache_dir=ROOT / "data/pa_models", *, local_files_only=False):
        import fastembed
        from huggingface_hub import snapshot_download

        path = snapshot_download(
            "Qdrant/bge-small-en-v1.5-onnx-Q",
            revision=REVISION,
            local_files_only=local_files_only,
            cache_dir=str(cache_dir),
            allow_patterns=[
                "config.json",
                "tokenizer.json",
                "tokenizer_config.json",
                "special_tokens_map.json",
                "model_optimized.onnx",
            ],
        )
        self.model = fastembed.TextEmbedding(
            MODEL,
            specific_model_path=path,
            threads=2,
            providers=["CPUExecutionProvider"],
        )
        self.model_version = f"{MODEL}@{REVISION}/onnx-Q/fastembed-{fastembed.__version__}/query-instruction-v1"

    def embed_query(self, text):
        # https://huggingface.co/BAAI/bge-small-en-v1.5#usage-for-retrieval
        return next(self.model.embed([INSTRUCTION + text]))

    def embed_documents(self, texts):
        return np.asarray(
            list(self.model.embed(texts, batch_size=16)), dtype=np.float32
        )


class FakeEmbeddingProvider:
    model_version = "test-word-count-v1"

    def embed_query(self, text):
        vector = np.zeros(2048, dtype=np.float32)
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vector[
                int(hashlib.sha256(word.encode()).hexdigest()[:8], 16) % len(vector)
            ] += 1
        return vector

    def embed_documents(self, texts):
        return np.stack([self.embed_query(t) for t in texts])
