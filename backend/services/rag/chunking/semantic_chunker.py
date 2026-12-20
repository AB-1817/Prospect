"""Split a document into passages that are still true on their own.

The section map Prospect already builds from the prospectus's own table of
contents does the hard part: a chunk knows which section it came from without
anyone guessing, and a filter can send a litigation question to the
litigation section. That is also why this package needed no new parser.

The rule a chunk must satisfy is that it can be read alone. A sentence saying
"this decreased by 12.4% over the previous year" is worthless without the
heading above it, so every chunk carries its section title in its own text,
and paragraphs are kept whole and overlapped rather than cut at a character
count.
"""

from __future__ import annotations

import re

from backend.services.rag.config import ChunkingConfig
from backend.services.rag.document_adapter import DocumentView
from backend.services.rag.normalization import Chunk, looks_like_a_table

_PARAGRAPH = re.compile(r"\n\s*\n")


def _paragraphs(text: str) -> list[str]:
    out: list[str] = []
    for block in _PARAGRAPH.split(text or ""):
        block = re.sub(r"[ \t]+", " ", block).strip()
        if block:
            out.append(block)
    return out


def chunk_page(view: DocumentView, page, cfg: ChunkingConfig,
               case_id: str) -> list[Chunk]:
    """Narrative chunks for one page, each carrying its heading."""
    section = view.section_for(page.pdf_page)
    title = section.title if section else ""
    chunks: list[Chunk] = []

    buffer: list[str] = []
    words = 0
    index = 0

    def flush() -> None:
        nonlocal buffer, words, index
        if not buffer:
            return
        body = "\n\n".join(buffer).strip()
        if len(body.split()) >= cfg.min_words:
            chunks.append(Chunk(
                chunk_id=f"{view.checksum[:12]}-p{page.pdf_page}-n{index}",
                case_id=case_id,
                document_id=view.document_id,
                doc_id=view.doc_id,
                file_name=view.file_name,
                doc_type=view.doc_type,
                confidentiality=view.confidentiality.value,
                checksum=view.checksum,
                # The heading is part of the passage, not metadata alone: a
                # chunk retrieved on its own has to say what it is about.
                text=f"[{title}]\n{body}" if title else body,
                pdf_page=page.pdf_page,
                printed_page=page.printed_page,
                kind="narrative",
                section_title=title,
                section_path=title,
                version_label=view.version_label,
                published_on=view.published_on,
                is_scanned=view.is_scanned,
                chunking_version=cfg.version,
            ))
            index += 1
        buffer, words = [], 0

    for para in _paragraphs(page.text):
        n = len(para.split())
        if n > cfg.max_words:
            # One very long paragraph: cut on sentence ends, never mid-figure.
            flush()
            sentences = re.split(r"(?<=[.;])\s+", para)
            run: list[str] = []
            count = 0
            for sentence in sentences:
                run.append(sentence)
                count += len(sentence.split())
                if count >= cfg.target_words:
                    buffer = [" ".join(run)]
                    words = count
                    flush()
                    # Carry the tail forward, so a statement split across the
                    # boundary is still whole in one of the two chunks.
                    carry = " ".join(run)[-cfg.overlap_words * 8:]
                    run = [carry] if carry else []
                    count = len(carry.split())
            if run:
                buffer = [" ".join(run)]
                words = count
                flush()
            continue

        if words + n > cfg.max_words:
            flush()
        buffer.append(para)
        words += n
        if words >= cfg.target_words:
            flush()

    flush()
    return chunks


def chunk_document(view: DocumentView, cfg: ChunkingConfig,
                   case_id: str) -> list[Chunk]:
    """Every chunk for one document, tables handled separately."""
    from backend.services.rag.chunking.table_chunker import chunk_table_page

    out: list[Chunk] = []
    for page in view.pages:
        if not (page.text or "").strip():
            continue
        if looks_like_a_table(page.text):
            out.extend(chunk_table_page(view, page, cfg, case_id))
        else:
            out.extend(chunk_page(view, page, cfg, case_id))
    return out
