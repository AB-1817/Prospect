"""Recognise the scanned documents once, so the pipeline can read them.

    python -m backend.ocr_pass

A newspaper page takes Tesseract about forty seconds, which is fine once and
impossible inside a web request. So recognition is an offline pass: it writes
each page's words and their boxes to `storage/ocr/<sha256>.json`, and from
then on the parser serves a recognised page exactly as it serves a typeset
one. Run it again and it skips what is already cached, unless `--again`.

The classification rule from `services/parser/ocr.py` applies here as it does
everywhere: a document above PUBLIC is never handed to an engine that reads
by uploading. With Tesseract installed, every document in this package is
read locally and nothing leaves the machine.

Recognised pages get no concession at the verification gate. A quote still
has to be found on the page and the figure still has to be inside the quote,
and recognised text is noisier than typeset text, so expect more readings
from these documents to be refused. That is the gate working.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import fitz

from backend.config import settings
from backend.models.core import Confidentiality
from backend.services.parser import ocr
from backend.services.parser.pdf_parser import ParsedDocument, sha256_file

#: Documents whose classification the file tree records rather than the
#: database, so the pass can run before anything has been ingested.
_CONFIDENTIAL_DIRS = ("03_Redacted_Internal_Data", "04_Restricted")


def _say(line: str = "") -> None:
    out = sys.stdout
    out.write(line.encode(out.encoding or "utf-8", "replace")
              .decode(out.encoding or "utf-8") + "\n")
    out.flush()


def classification_of(path: Path) -> Confidentiality:
    """What a file's location says about who may see it.

    Read from the folder the package puts it in. Guessing less would mean
    asking the caller, and a caller who had to pass a classification by hand
    would eventually pass the wrong one.
    """
    parts = {p.name for p in path.parents}
    if parts & set(_CONFIDENTIAL_DIRS):
        return Confidentiality.CONFIDENTIAL
    return Confidentiality.PUBLIC


def scanned_pages(path: Path) -> list[int]:
    """The pages of this file that carry no extractable text."""
    doc = ParsedDocument(path)
    try:
        return [n for n in range(1, doc.page_count + 1)
                if doc.page(n).is_scanned]
    finally:
        doc.close()


def run(root: Path, *, again: bool, limit: int | None,
        dpi: int = ocr.DPI) -> int:
    engines = ocr.available_engines()
    if not engines:
        _say("No OCR engine is installed.")
        _say("Install Tesseract and make sure `tesseract` is on PATH:")
        _say("  winget install UB-Mannheim.TesseractOCR")
        _say("Until then the scans stay registered, audited and unread, and "
             "the exception report says so.")
        return 2
    engine = engines[0]
    _say(f"engine: {engine.name} ({'local' if engine.local else 'remote'}), "
         f"{dpi} dpi")

    files = sorted(p for p in root.rglob("*.pdf") if p.is_file())
    total_pages = 0
    started = time.time()

    for path in files:
        pages = scanned_pages(path)
        if not pages:
            continue
        checksum = sha256_file(path)
        classification = classification_of(path)
        already = (ocr.cached(checksum) or {}).get("pages", {})
        outstanding = (pages if again
                       else [n for n in pages if str(n) not in already])
        todo = outstanding[:limit] if limit else outstanding

        _say()
        _say(f"{path.name}")
        note = (f"  {len(pages)} scanned page(s), classified "
                f"{classification.value}; {len(todo)} to read")
        cached_now = len(pages) - len(outstanding)
        if cached_now:
            note += f", {cached_now} already cached"
        if len(todo) < len(outstanding):
            note += f", {len(outstanding) - len(todo)} held back by --limit"
        _say(note)
        if not todo:
            continue
        if not engine.local and classification != Confidentiality.PUBLIC:
            _say(f"  REFUSED: {engine.name} reads a page by sending it to a "
                 f"remote service and this document is "
                 f"{classification.value}. Left unread.")
            continue

        read: dict[int, dict] = {}
        for number in todo:
            t0 = time.time()
            payload = ocr.read_page(path, number, classification,
                                    engine=engine, dpi=dpi)
            read[number] = payload
            total_pages += 1
            _say(f"    p{number:<3} {len(payload['words']):>5} words  "
                 f"confidence {payload['confidence']:.2f}  "
                 f"{time.time() - t0:.0f}s")
            # Written per page rather than per document: a pass over a long
            # scan that is interrupted should not throw away the pages it
            # has already paid for.
            ocr.store(checksum, path, read, engine=engine.name, dpi=dpi)

    _say()
    if total_pages:
        _say(f"{total_pages} page(s) recognised in "
             f"{time.time() - started:.0f}s. Cached under "
             f"{ocr.cache_dir()}.")
        _say("Re-run the extraction pass to read fields from them.")
    else:
        _say("Nothing to do: every scanned page is already cached.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.ocr_pass",
        description="Recognise the scanned documents and cache the result.")
    parser.add_argument("--root", type=Path, default=settings.sources_dir,
                        help="folder to scan (default: data/sources)")
    parser.add_argument("--again", action="store_true",
                        help="re-read pages that are already cached")
    parser.add_argument("--limit", type=int, default=None,
                        help="read at most this many pages per document")
    parser.add_argument("--dpi", type=int, default=ocr.DPI,
                        help=f"rendering resolution (default: {ocr.DPI})")
    args = parser.parse_args(argv)
    if not args.root.exists():
        _say(f"No such folder: {args.root}")
        return 2
    return run(args.root, again=args.again, limit=args.limit, dpi=args.dpi)


if __name__ == "__main__":
    raise SystemExit(main())
