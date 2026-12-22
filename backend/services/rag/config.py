"""Settings for the research subsystem, and the reasons behind the defaults.

Everything here is additive. With `RAG_ENABLED` false -- which is the default
-- no index is built, no router answers, and Prospect behaves exactly as it
did before this package existed.

Two decisions are worth stating in the open, because they are constraints
rather than preferences.

**Confidential documents are never embedded remotely.** Prospect's rule is
that a document above public does not leave the machine, and an embedding of
a sentence is a derivative of that sentence. There is no local embedding
model in this deployment (see below), so a confidential document is indexed
lexically and never densely. It is still retrievable, by BM25, for a reader
whose role may see it; it is simply never sent anywhere.

**There is no cross-encoder reranker.** A cross-encoder means torch and a
model of a few hundred megabytes. The API runs on a 512 MB instance, and the
first thing that would happen in front of a judge is an out-of-memory kill.
`EvidenceReranker` is deterministic instead, and ranks on things this corpus
actually makes available: lexical overlap, the source hierarchy the
catalogue already defines, and whether the chunk's period matches the one the
question asked for. Where a cross-encoder becomes affordable it implements
the same `Reranker` interface and the evaluation harness will say whether it
earned its place.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from backend.config import BASE_DIR


def _dotenv() -> dict[str, str]:
    """`.env`, parsed, as a fallback behind the real environment.

    Every other setting in Prospect is read by pydantic from `.env`, and
    pydantic does not copy what it reads into `os.environ`. These settings
    are read with `os.getenv`, so `RAG_ENABLED=true` written in `.env` --
    the file the application tells a reader to put settings in -- did
    nothing at all, and the screen went on saying the flag was not set.
    Reading the file here makes the documented place work.

    The process environment still wins, so a shell export, a container and
    `render.yaml` all keep their precedence over the file.
    """
    # The test suite sets this, so a developer's own `.env` never decides
    # what a test sees. A test that asserts the flag is off by default has
    # to be answering for the shipped default, not for this machine.
    if os.getenv("PROSPECT_IGNORE_DOTENV"):
        return {}
    path = BASE_DIR / ".env"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        value = value.strip()
        # Quotes around a value are a shell habit, not part of the value.
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[name.strip()] = value
    return out


def _env(name: str) -> str | None:
    """The process environment first, then `.env`, then nothing."""
    found = os.getenv(name)
    if found is not None:
        return found
    return _dotenv().get(name)


def _flag(name: str, default: bool = False) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int((_env(name) or "").strip() or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float((_env(name) or "").strip() or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class ChunkingConfig:
    """Versioned, because a benchmark result is meaningless without it."""

    version: str = "chunk-1.0.0"
    #: Target and ceiling for a narrative chunk, in words rather than tokens:
    #: no tokenizer is a dependency here, and words are within ~35% of tokens
    #: for this corpus, which is close enough for a budget and exact enough to
    #: reproduce.
    target_words: int = 220
    max_words: int = 320
    overlap_words: int = 40
    #: A table row group small enough to keep its headings in view.
    table_rows_per_chunk: int = 12
    #: Below this, a chunk is boilerplate or a stray heading and is dropped
    #: rather than indexed as evidence.
    min_words: int = 12


@dataclass(frozen=True)
class RetrievalConfig:
    version: str = "retrieval-1.0.0"
    lexical_candidates: int = 40
    vector_candidates: int = 40
    #: Reciprocal rank fusion's damping constant. 60 is the value the original
    #: paper used and the one every comparison in the literature assumes; it is
    #: here as a named setting so a tuning run can move it and say that it did.
    rrf_k: int = 60
    rerank_candidates: int = 24
    final_k: int = 8
    #: Two chunks sharing this share of their words are the same passage twice.
    near_duplicate_jaccard: float = 0.82
    #: The answer prompt's evidence budget, in words.
    context_word_budget: int = 2200


@dataclass(frozen=True)
class RagConfig:
    enabled: bool = field(default_factory=lambda: _flag("RAG_ENABLED", False))
    #: Dense retrieval is optional. Without it the hybrid is lexical alone,
    #: and every answer and metric says so rather than implying a vector half
    #: that never ran.
    dense_enabled: bool = field(default_factory=lambda: _flag("RAG_DENSE_ENABLED", False))
    embedding_model: str = field(
        default_factory=lambda: _env("RAG_EMBEDDING_MODEL") or "text-embedding-004")
    embedding_dimensions: int = field(
        default_factory=lambda: _int("RAG_EMBEDDING_DIMENSIONS", 768))
    embedding_batch: int = field(default_factory=lambda: _int("RAG_EMBEDDING_BATCH", 32))
    answer_model: str = field(default_factory=lambda: _env("RAG_ANSWER_MODEL") or "")
    #: Below this fused score nothing is treated as evidence, and the answer
    #: abstains instead of reaching for the best of a bad set.
    min_evidence_score: float = field(
        default_factory=lambda: _float("RAG_MIN_EVIDENCE_SCORE", 0.015))
    #: An answer needs at least this many surviving chunks to be attempted.
    min_evidence_chunks: int = field(
        default_factory=lambda: _int("RAG_MIN_EVIDENCE_CHUNKS", 1))
    cache_enabled: bool = field(default_factory=lambda: _flag("RAG_CACHE_ENABLED", True))
    chunking: ChunkingConfig = field(default_factory=ChunkingConfig)
    retrieval: RetrievalConfig = field(default_factory=RetrievalConfig)

    @property
    def index_version(self) -> str:
        """What an index was built by. A cache key, and a benchmark's label."""
        dense = f"+{self.embedding_model}@{self.embedding_dimensions}" if self.dense_enabled else ""
        return f"{self.chunking.version}/{self.retrieval.version}{dense}"


def load_config() -> RagConfig:
    """Read the environment afresh, so a test can set a flag and see it."""
    return RagConfig()
