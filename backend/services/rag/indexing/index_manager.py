"""Build, cache and invalidate one case's index.

The index is derived data and is treated as such: it is built from documents
the case already holds, it is keyed on their checksums, and it is thrown away
and rebuilt when they change. Nothing here is a source of truth, so losing it
costs time and never evidence.

It is held in memory rather than in a table. For this corpus that is the
right size of solution -- one 600-page prospectus produces a few thousand
chunks, which build in a few seconds and search in milliseconds -- and it
avoids a schema, a migration and a second copy of confidential text on disk.
A deployment serving many cases at once would move this behind the same
interface into Postgres; the retriever would not change.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from backend.services.rag import document_adapter
from backend.services.rag.chunking.semantic_chunker import chunk_document
from backend.services.rag.config import RagConfig, load_config
from backend.services.rag.embeddings.provider import (get_provider,
                                                      may_embed_remotely)
from backend.services.rag.indexing.lexical_index import LexicalIndex, build
from backend.services.rag.normalization import Chunk


@dataclass
class CaseIndex:
    case_id: str
    index_version: str
    corpus_fingerprint: str
    lexical: LexicalIndex
    chunks: dict[str, Chunk]
    vectors: dict[str, list[float]] = field(default_factory=dict)
    documents: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    built_at: float = field(default_factory=time.time)
    build_seconds: float = 0.0
    dense_state: str = "not run"

    @property
    def dense_available(self) -> bool:
        return bool(self.vectors)

    def summary(self) -> dict:
        return {
            "case_id": self.case_id,
            "index_version": self.index_version,
            "corpus_fingerprint": self.corpus_fingerprint,
            "chunks": len(self.chunks),
            "documents": self.documents,
            "documents_skipped": self.skipped,
            "dense": self.dense_state,
            "dense_vectors": len(self.vectors),
            "built_at": self.built_at,
            "build_seconds": round(self.build_seconds, 2),
        }


_CACHE: dict[str, CaseIndex] = {}


def fingerprint(db: Session, case_id: str, cfg: RagConfig) -> str:
    """What the index was built from.

    Every document's checksum and the configuration version. A new document,
    a replaced one, or a change to chunking or retrieval settings all produce
    a different fingerprint, and a different fingerprint means the cached
    index is stale and is rebuilt. This is also the cache key for answers, so
    a stale answer cannot outlive the documents it came from.
    """
    parts = [cfg.index_version]
    for doc in document_adapter.documents_for_case(db, case_id):
        parts.append(f"{doc.checksum_sha256}:{doc.version_label or ''}")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def build_index(db: Session, case_id: str,
                cfg: RagConfig | None = None) -> CaseIndex:
    cfg = cfg or load_config()
    started = time.perf_counter()
    chunks: dict[str, Chunk] = {}
    documents: list[dict] = []
    skipped: list[dict] = []

    for document in document_adapter.documents_for_case(db, case_id):
        view = document_adapter.view(document)
        if view is None:
            skipped.append({"file_name": document.file_name,
                            "reason": "the file could not be read from storage"})
            continue
        made = chunk_document(view, cfg.chunking, case_id)
        for chunk in made:
            chunk.scoring_tokens           # tokenise once, at build time
            chunks[chunk.chunk_id] = chunk
        documents.append({
            "document_id": document.id,
            "file_name": document.file_name,
            "doc_type": view.doc_type,
            "confidentiality": view.confidentiality.value,
            # The pages actually read, not the count stored at ingest: that
            # one is 0 for a .docx, which made the summary read as though a
            # document with chunks had no pages.
            "pages": len(view.pages),
            "chunks": len(made),
        })

    index = CaseIndex(
        case_id=case_id,
        index_version=cfg.index_version,
        corpus_fingerprint=fingerprint(db, case_id, cfg),
        lexical=build(list(chunks.values())),
        chunks=chunks,
        documents=documents,
        skipped=skipped,
    )

    provider = get_provider()
    if not cfg.dense_enabled:
        index.dense_state = "disabled: RAG_DENSE_ENABLED is off"
    elif not getattr(provider, "available", False):
        index.dense_state = f"unavailable: {getattr(provider, 'reason', 'no provider')}"
    else:
        # Public chunks only. A confidential page is indexed lexically and is
        # never sent anywhere, which is the rule the rest of Prospect keeps.
        sendable = [c for c in chunks.values() if may_embed_remotely(c.confidentiality)]
        held = len(chunks) - len(sendable)
        try:
            for start in range(0, len(sendable), cfg.embedding_batch):
                batch = sendable[start:start + cfg.embedding_batch]
                for chunk, vector in zip(batch, provider.embed([c.text for c in batch])):
                    index.vectors[chunk.chunk_id] = vector
                    chunk.embedding_model = provider.model
            index.dense_state = (
                f"{len(index.vectors)} chunks embedded with {provider.model}"
                + (f"; {held} withheld as above public" if held else ""))
        except Exception as exc:                        # noqa: BLE001
            # The lexical index is already built and complete, so retrieval
            # still works. Degrade loudly, never silently.
            index.vectors.clear()
            index.dense_state = f"failed: {type(exc).__name__}: {exc}"

    index.build_seconds = time.perf_counter() - started
    return index


def get_index(db: Session, case_id: str, cfg: RagConfig | None = None,
              rebuild: bool = False) -> CaseIndex:
    """The cached index for a case, rebuilt when its documents changed."""
    cfg = cfg or load_config()
    current = fingerprint(db, case_id, cfg)
    cached = _CACHE.get(case_id)
    if cached is not None and not rebuild and cached.corpus_fingerprint == current:
        return cached
    index = build_index(db, case_id, cfg)
    _CACHE[case_id] = index
    return index


def invalidate(case_id: str | None = None) -> None:
    if case_id is None:
        _CACHE.clear()
    else:
        _CACHE.pop(case_id, None)
