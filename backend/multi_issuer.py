"""Run the pipeline against an issuer it was never tuned on.

    python -m backend.multi_issuer                      every issuer on disk
    python -m backend.multi_issuer --issuer atomberg    one of them
    python -m backend.multi_issuer --live               read with the model too

The prototype was built and measured against one prospectus. A system that
works on the document it was written against and nothing else is a system that
has memorised a document, and nothing here would say so. This points the same
code at other issuers' offer documents and reports what happens.

**This measures coverage, not accuracy, and the difference is the whole
point.** There are hand annotations for Tonbo and for no one else, so for
these issuers there is nothing to be right or wrong against. What can be
measured without an answer key is honest and still worth knowing:

  * does the contents page parse into a section map at all;
  * do the sections the catalogue names exist in this document;
  * does every field reach a page, or does the router fall back to page 1;
  * how many readings the gate accepts, and which check stopped the rest.

An accepted reading here means the gate could prove the figure sits in the
cell the model said it did. It does not mean the figure is the right one.
Only a person reading the page can say that, which is why every accepted
value is printed with its page and its sentence: this output is meant to be
spot-checked, not believed. `accuracy` is deliberately absent from the JSON.

Put each issuer's public documents in `data/issuers/<slug>/`, which git
ignores. Nothing confidential belongs there, and the same classification
rules apply as everywhere else: a document above public is never sent to a
remote model.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field as dc_field
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.config import BASE_DIR, settings
from backend.db import Base
from backend.models.core import Confidentiality, ExtractedField
from backend.services.extractor import diagnosis
from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.extractor.router import FRONT_MATTER, route_field
from backend.services.ingest import classify
from backend.services.parser.pdf_parser import build_page_labels, load
from backend.services.parser.section_map import (build_section_map,
                                                 find_section, find_toc_pages)

ISSUERS_DIR = BASE_DIR / "data" / "issuers"
OUT_DIR = settings.storage_dir / "evaluation" / "issuers"

#: Routing that lands on this many pages has almost certainly fallen back to
#: "the first forty pages" rather than found a section.
FALLBACK_HINT = 20


@dataclass
class DocReport:
    name: str
    doc_type: str
    confidentiality: str
    pages: int = 0
    toc_pages: list[int] = dc_field(default_factory=list)
    sections: int = 0
    sections_needed: int = 0
    sections_resolved: int = 0
    sections_missing: list[str] = dc_field(default_factory=list)
    routed: int = 0
    routed_by_fallback: list[str] = dc_field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        return {k: v for k, v in d.items() if v != "" or k == "error"}


def _say(msg: str = "") -> None:
    print(msg, flush=True)


def issuer_dirs(only: str | None) -> list[Path]:
    if not ISSUERS_DIR.exists():
        return []
    dirs = sorted(p for p in ISSUERS_DIR.iterdir() if p.is_dir())
    if only:
        dirs = [p for p in dirs if p.name == only]
    return dirs


def inspect(path: Path, specs) -> DocReport:
    """Parse one document and see how much of the catalogue it can serve."""
    cls = classify(str(path))
    rep = DocReport(name=path.name, doc_type=cls.doc_type.value,
                    confidentiality=cls.confidentiality.value)
    try:
        doc = load(str(path))
    except Exception as exc:                      # a file we cannot read at all
        rep.error = f"{type(exc).__name__}: {exc}"
        return rep

    rep.pages = doc.page_count
    rep.toc_pages = find_toc_pages(doc)
    sections = build_section_map(doc)
    rep.sections = len(sections)

    mine = [s for s in specs if s.sought_in(rep.doc_type)]
    needed = sorted({n for s in mine for n in (s.sections or ())})
    missing = [n for n in needed
               if n.upper() != FRONT_MATTER and not find_section(sections, n)]
    rep.sections_needed = len(needed)
    rep.sections_resolved = len(needed) - len(missing)
    rep.sections_missing = missing

    cache: dict[int, str] = {}
    for spec in mine:
        route = route_field(doc, spec, sections, cache)
        if not route.pages:
            continue
        rep.routed += 1
        # No section matched, so the router widened to the front of the book.
        if not route.sections_used or len(route.pages) > FALLBACK_HINT:
            rep.routed_by_fallback.append(spec.key)
    return rep


def read_live(paths: list[Path], slug: str, limit: int | None, say=_say) -> dict:
    """Read every public document's fields with the model, through the gate.

    A prospectus alone does not exercise the catalogue. Six fields are stated
    authoritatively by the exchange filing, five by the anchor intimation, one
    by the rating letter, and three more are corroborated by the price band
    advertisement -- so reading only the prospectus leaves a quarter of the
    catalogue untested and reports it as "nothing found", which blames the
    model for a document nobody supplied.
    """
    import backend.models  # noqa: F401
    from backend.models.core import Document
    from backend.services.extractor.pipeline import ExtractionPipeline
    from backend.services.extractor.providers import get_extractor
    from backend.services.ingest import ingest_file

    llm = get_extractor()
    if not llm.available:
        raise SystemExit("No model is configured. Set GROQ_API_KEY or GEMINI_API_KEY.")

    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()

    run = f"issuer-{slug}"
    pipeline = ExtractionPipeline(db, run, llm=llm)
    catalogue = load_catalogue().specs
    rows, calls, cached, withheld = [], 0, 0, []
    started = time.perf_counter()

    for path in paths:
        if classify(str(path)).confidentiality != Confidentiality.PUBLIC:
            # The same rule as everywhere else: above public, it does not go to
            # a model at all. Named here so the absence is visible, not silent.
            withheld.append(path.name)
            continue
        doc: Document = ingest_file(db, run, path)
        specs = [s for s in catalogue if s.sought_in(doc.doc_type.value)]
        if limit:
            specs = specs[:limit]
        if not specs:
            continue
        labels = build_page_labels(load(str(path)))
        say(f"      -- {path.name} ({doc.doc_type.value}, {len(specs)} fields)")

        # One run for every field, not one run per field. `run` re-parses the
        # document and rebuilds the section map each time it is called, and
        # clears the page-text cache with it: asking it for one field at a
        # time parsed a 580-page prospectus forty-eight times over and never
        # finished.
        report = pipeline.run(doc, only=[s.key for s in specs])
        calls, cached = calls + report.calls, cached + report.cached

        for spec in specs:
            ef = db.execute(select(ExtractedField).where(
                ExtractedField.field_key == spec.key,
                ExtractedField.document_id == doc.id)
                .order_by(ExtractedField.id.desc())).scalars().first()
            outcome = next((o for o in report.outcomes
                            if o.spec.key == spec.key), None)
            if ef is None and outcome is None:
                continue
            found = bool(ef and ef.raw_value)
            stage = diagnosis.stage(
                status=(ef.status.value if ef else None),
                failed_check=((ef.gate_report or {}).get("failed_check")
                              if ef else None),
                missing_reason=(ef.missing_reason if ef else None),
                # Without an answer key nobody knows which page held the
                # answer, so a router miss cannot be told from a model miss
                # here. "Unknown" is the only true answer; guessing invents one.
                answer_was_on_a_routed_page=None,
                found=found)
            rows.append({
                "key": spec.key,
                "document": path.name,
                "doc_type": doc.doc_type.value,
                "critical": spec.is_critical,
                "accepted": bool(ef and ef.is_usable),
                "stage": stage,
                "read": (ef.raw_value if ef else None),
                "page_printed": (labels.get(ef.page, ef.page)
                                 if ef and ef.page else None),
                "quote": ((ef.quote or "")[:160] if ef else None),
                "model": (ef.model_name if ef else None),
                "reason": ((ef.missing_reason or "")[:160] if ef else ""),
                "pages_shown": (list(outcome.pages) if outcome else []),
            })
            mark = "accept" if rows[-1]["accepted"] else stage.lower()
            say(f"  {mark:16s} {spec.key:34s} {str(rows[-1]['read'])[:44]!r}")

    db.close()
    # A corroborated field is read from two documents, so a reading is not a
    # field. Both are reported: readings say how the gate did, distinct fields
    # say how much of the catalogue came out usable.
    keys = {r["key"] for r in rows}
    keys_accepted = {r["key"] for r in rows if r["accepted"]}
    crit_keys = {r["key"] for r in rows if r["critical"]}
    crit_accepted = {r["key"] for r in rows if r["critical"] and r["accepted"]}
    return {
        "provider": type(llm).__name__,
        "model": settings.groq_model if settings.reader == "groq" else settings.gemini_model,
        "documents_read": sorted({r["document"] for r in rows}),
        "documents_withheld_as_not_public": withheld,
        "readings_attempted": len(rows),
        "readings_accepted": sum(1 for r in rows if r["accepted"]),
        "fields_attempted": len(keys),
        "accepted": len(keys_accepted),
        "accepted_pct": (f"{100 * len(keys_accepted) / len(keys):.1f}"
                         if keys else "0.0"),
        "critical_attempted": len(crit_keys),
        "critical_accepted": len(crit_accepted),
        "of_the_whole_catalogue": f"{len(keys_accepted)}/{len(catalogue)}",
        "where_it_was_lost": diagnosis.summarise([r["stage"] for r in rows]),
        "calls": calls,
        "from_cache": cached,
        "seconds": round(time.perf_counter() - started, 1),
        # Said in the data as well as the prose, so a reader of the JSON alone
        # cannot mistake an acceptance rate for an accuracy.
        "accuracy": None,
        "accuracy_note": ("not measurable: there are no hand annotations for "
                          "this issuer, so an accepted reading is one the gate "
                          "could prove sits in the cell the model named, not "
                          "one a person has confirmed is right"),
        "rows": rows,
    }


def run(slug_dir: Path, live: bool, limit: int | None) -> dict:
    specs = load_catalogue().specs
    files = sorted(p for p in slug_dir.rglob("*")
                   if p.is_file() and p.suffix.lower() in {".pdf", ".docx", ".xlsx", ".pptx"})
    _say(f"\n=== {slug_dir.name}  ({len(files)} documents)")
    if not files:
        _say("    nothing to read")
        return {"issuer": slug_dir.name, "documents": []}

    out: dict = {"issuer": slug_dir.name, "documents": [], "live": {}}
    for path in files:
        rep = inspect(path, specs)
        out["documents"].append(rep.to_dict())
        if rep.error:
            _say(f"    {path.name}: UNREADABLE -- {rep.error}")
            continue
        _say(f"    {path.name}")
        _say(f"      {rep.pages} pages, contents on {rep.toc_pages or 'no page found'}, "
             f"{rep.sections} sections mapped")
        if rep.sections_needed:
            _say(f"      catalogue sections resolved: "
                 f"{rep.sections_resolved}/{rep.sections_needed}"
                 + (f"   missing: {', '.join(rep.sections_missing)}"
                    if rep.sections_missing else ""))
            _say(f"      fields routed to a page: {rep.routed}"
                 + (f"   fell back to the front of the book: "
                    f"{len(rep.routed_by_fallback)}"
                    if rep.routed_by_fallback else ""))

    if live:
        _say(f"\n    reading {slug_dir.name}'s documents with the model:")
        out["live"] = read_live(files, slug_dir.name, limit)
        lv = out["live"]
        if lv.get("fields_attempted"):
            _say(f"\n      accepted by the gate: {lv['accepted']}/"
                 f"{lv['fields_attempted']} fields ({lv['accepted_pct']}%), "
                 f"critical {lv['critical_accepted']}/{lv['critical_attempted']}")
            _say(f"      of the whole catalogue: {lv['of_the_whole_catalogue']}"
                 "   (a field whose document nobody supplied is not attempted)")
            for name, n in lv["where_it_was_lost"]["counts"].items():
                _say(f"        {name:18s} {n}")
            if lv["documents_withheld_as_not_public"]:
                _say("      withheld from the model as not public: "
                     + ", ".join(lv["documents_withheld_as_not_public"]))
            _say("      no accuracy is reported: there is no answer key for "
                 "this issuer.")
        else:
            _say("      nothing here that the catalogue reads.")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.multi_issuer",
        description="Run the pipeline against issuers it was not tuned on.")
    parser.add_argument("--issuer", help="one folder under data/issuers")
    parser.add_argument("--live", action="store_true",
                        help="also read the prospectus with the configured model")
    parser.add_argument("--limit", type=int,
                        help="read only the first N fields, to keep a live run short")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    dirs = issuer_dirs(args.issuer)
    if not dirs:
        _say(f"No issuer folders under {ISSUERS_DIR}.")
        _say("Put each issuer's public documents in data/issuers/<slug>/.")
        return 2

    results = [run(d, args.live, args.limit) for d in dirs]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for res in results:
        path = OUT_DIR / f"{res['issuer']}.json"
        path.write_text(json.dumps(res, indent=2), encoding="utf-8")
        _say(f"\nWrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
