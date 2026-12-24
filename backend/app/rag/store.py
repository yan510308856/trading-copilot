"""Build a self-contained index. No application DB migrations or live data."""

import hashlib
import os
from tempfile import NamedTemporaryFile
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import yaml
from app.config import ROOT
from app.harness.compactor import count_tokens
from .embeddings import EmbeddingProvider

SOURCE = ROOT / "knowledge/pa_en"
INDEX = ROOT / "data/pa_kb.sqlite3"
HEADINGS = [
    "Context",
    "Criteria",
    "Common Misread",
    "Failure Clue",
    "Confirmation Needed",
]
FIELDS = ("chunk_id", "title", "pattern", "category", "market_regime", "version")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def parse(source=SOURCE):
    cards = {}
    for path in sorted(Path(source).glob("*.md")):
        parts = re.split(r"(?m)^---[ \t]*$", path.read_text(encoding="utf8"))
        if parts[0].strip() or len(parts) < 3 or len(parts) % 2 == 0:
            raise ValueError(f"{path}: invalid frontmatter")
        for header, body in zip(parts[1::2], parts[2::2], strict=True):
            meta = yaml.safe_load(header)
            if (
                not isinstance(meta, dict)
                or set(meta) != set(FIELDS)
                or any(
                    not isinstance(meta[k], str) or not meta[k].strip()
                    for k in FIELDS[:-1]
                )
            ):
                raise ValueError(f"{path}: invalid fields")
            cid = meta["chunk_id"]
            if not re.fullmatch(r"PA-[A-Z]+-[0-9]{3}", cid) or cid in cards:
                raise ValueError(f"duplicate or invalid ID {cid}")
            if (
                type(meta["version"]) is not int
                or meta["version"] != 1
                or meta["pattern"]
                not in ("double_bottom", "three_push_wedge", "support_buy", "general")
                or meta["category"]
                not in ("positive", "counterexample", "confusable", "context", "signal")
            ):
                raise ValueError(f"{cid}: invalid metadata")
            sections = re.split(r"(?m)^## (.+)$", body)
            if (
                sections[0].strip()
                or sections[1::2] != HEADINGS
                or not all(x.strip() for x in sections[2::2])
            ):
                raise ValueError(f"{cid}: invalid sections")
            words = len(
                re.findall(
                    r"[A-Za-z0-9]+(?:[-'.][A-Za-z0-9]+)*", " ".join(sections[2::2])
                )
            )
            if not 100 <= words <= 220:
                raise ValueError(f"{cid}: {words} words")
            raw = f"---{header}---{body}".strip()
            cards[cid] = dict(
                **meta,
                raw=raw,
                words=words,
                content_hash=digest(raw),
                passage=meta["title"]
                + "\n"
                + "\n".join(s.strip() for s in sections[2::2]),
            )
    if len(cards) < 2:
        raise ValueError("need at least two cards")
    return [cards[k] for k in sorted(cards)]


def normalize(x):
    x = np.asarray(x, dtype="<f4")
    norm = np.linalg.norm(x, axis=-1, keepdims=True)
    if not np.isfinite(norm).all() or (norm == 0).any():
        raise ValueError("invalid embedding")
    return x / norm


def build(provider: EmbeddingProvider, path=INDEX, source=SOURCE):
    cards = parse(source)
    vectors = normalize(provider.embed_documents([c["passage"] for c in cards]))
    if vectors.ndim != 2 or len(vectors) != len(cards):
        raise ValueError("embedding shape mismatch")
    similarities = vectors @ vectors.T
    np.fill_diagonal(similarities, -np.inf)
    i, j = np.unravel_index(similarities.argmax(), similarities.shape)
    if similarities[i, j] > 0.88:
        raise ValueError(
            [
                (
                    cards[a]["chunk_id"],
                    cards[b]["chunk_id"],
                    round(float(similarities[a, b]), 5),
                )
                for a, b in zip(*np.where(np.triu(similarities, 1) > 0.88))
            ]
        )
    version = digest("".join(c["content_hash"] for c in cards))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size:
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as existing:
            if not existing.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pa_cards'"
            ).fetchone():
                raise ValueError("not a PA index")
    with NamedTemporaryFile(
        dir=path.parent, prefix=path.name + ".", delete=False
    ) as temp:
        tmp = Path(temp.name)
    try:
        _write(tmp, cards, vectors, version, provider.model_version)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return dict(
        cards=len(cards),
        words=sum(c["words"] for c in cards),
        tokens=count_tokens([{"content": "\n\n".join(c["raw"] for c in cards)}]),
        pairs=len(cards) * (len(cards) - 1) // 2,
        max_cosine=float(similarities[i, j]),
        closest=[cards[i]["chunk_id"], cards[j]["chunk_id"]],
        corpus_version=version,
        embedding_model_version=provider.model_version,
    )


def _write(path, cards, vectors, version, model_version):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE pa_cards(chunk_id TEXT PRIMARY KEY,title TEXT,pattern TEXT,
            category TEXT,market_regime TEXT,version INTEGER,raw TEXT,content_hash TEXT,
            corpus_version TEXT,embedding_model_version TEXT,vector BLOB)""")
        db.execute(
            "CREATE VIRTUAL TABLE pa_fts USING fts5(chunk_id UNINDEXED,passage,tokenize='porter unicode61')"
        )
        for card, v in zip(cards, vectors, strict=True):
            db.execute(
                "INSERT INTO pa_cards VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    *(card[k] for k in FIELDS),
                    card["raw"],
                    card["content_hash"],
                    version,
                    model_version,
                    v.tobytes(),
                ),
            )
            db.execute(
                "INSERT INTO pa_fts VALUES(?,?)", (card["chunk_id"], card["passage"])
            )
