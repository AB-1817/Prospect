"""Build a complete run from the bundled documents, in one command.

    python -m backend.demo

A demonstration should not begin with twenty minutes of clicking, and it
should not begin with a database somebody prepared by hand either -- a seeded
run proves nothing about a pipeline. This builds the real thing: the bundled
documents are registered with their checksums, every field is read, every
reading goes through the verification gate, the conflicts scan runs, the
appraisal is computed, and the four outputs are written and reconciled.

The readings come from the hand annotations rather than from Gemini unless
`--model` is passed. That is not a shortcut around the hard part. Each
annotation is pushed through exactly the same gate, against the same PDFs, and
an annotation whose sentence is not on its cited page is refused exactly as a
model's answer would be. What it buys is a demonstration that does not depend
on a network, a quota or a key -- and a run whose numbers can be checked
against a page by anyone in the room.

Pass --model to run the same pipeline against Gemini instead, which needs
GEMINI_API_KEY set. Everything downstream is identical; only the source of the
proposed readings changes.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import select

from backend.config import settings
from backend.db import Base, SessionLocal, engine
from backend.models.core import Document, DocumentType, Run
from backend.services import audit, conflicts, scorecard
from backend.services.engine import appraisal as appraisal_mod
from backend.services.extractor.annotations import AnnotationSource
from backend.services.extractor.gemini import GeminiExtractor
from backend.services.extractor.pipeline import ExtractionPipeline
from backend.services.ingest import ingest_directory
from backend.services.output.release import NothingToRelease, release
from backend.services.policy.engine import load_policy

#: The tiers a field may be read from. A policy extract or an exposure deck is
#: registered and audited, but nothing is extracted from it by the model: both
#: are classified confidential and neither leaves this machine.
READABLE = (DocumentType.RHP, DocumentType.EXCHANGE, DocumentType.ANCHOR,
            DocumentType.RATING, DocumentType.PRICE_BAND_AD)

ISSUER = "Tonbo Imaging India Limited"


def _say(line: str = "") -> None:
    """Print, surviving a Windows console that cannot encode a rupee sign."""
    sys.stdout.write(line.encode(sys.stdout.encoding or "utf-8", "replace")
                     .decode(sys.stdout.encoding or "utf-8") + "\n")
    sys.stdout.flush()


def _rule(title: str) -> None:
    _say()
    _say(f"-- {title} " + "-" * max(0, 64 - len(title)))


def build(run_id: str, *, use_model: bool, reviewer: str,
          fresh: bool = False) -> int:
    if fresh:
        # The document registry is global and deduped on SHA-256: the same
        # bytes are the same document, and a file already registered is
        # reused rather than classified again. That is right -- a reviewer
        # who corrects a classification must not have it silently undone --
        # but it means a registry built before a classifier fix keeps the
        # old answer forever. Starting over is the honest way to get a
        # clean comparison, and it is explicit rather than automatic
        # because it discards every reviewer decision with it.
        Base.metadata.drop_all(bind=engine)
        _say("Dropped every table. Rebuilding from the documents on disk.")
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.execute(select(Run).where(Run.run_id == run_id)
                      ).scalar_one_or_none():
            _say(f"A run named {run_id!r} already exists. Choose another name "
                 f"with --run, or delete the database to start over.")
            return 2

        sources = settings.sources_dir
        if not sources.exists():
            _say(f"No bundled documents at {sources}. The demo reads the "
                 f"supplied package from data/sources.")
            return 2

        policy = load_policy()
        db.add(Run(run_id=run_id, issuer=ISSUER, stage="documents",
                   policy_hash=policy.hash,
                   model_name=settings.gemini_model if use_model else ""))
        db.flush()
        audit.record(db, run_id, "run.created", actor=reviewer,
                     actor_kind="human", subject=ISSUER,
                     payload={"policy_version": policy.version,
                              "policy_hash": policy.hash}, commit=True)

        # -- 1. the registry ------------------------------------------
        _rule("documents")
        docs = ingest_directory(db, run_id, sources, actor=reviewer)
        for doc in docs:
            _say(f"  {doc.doc_id:16s} {doc.doc_type.value:14s} "
                 f"{doc.page_count:>4} pages  {doc.confidentiality.value:12s} "
                 f"{doc.file_name}")
        _say(f"  {len(docs)} documents, each with a SHA-256 checksum.")

        # -- 2. reading, and the gate ----------------------------------
        _rule("extraction and the verification gate")
        llm = GeminiExtractor() if use_model else AnnotationSource()
        if use_model and not settings.gemini_api_key:
            _say("  GEMINI_API_KEY is not set. Run without --model to use the "
                 "hand annotations through the same gate.")
            return 2
        pipeline = ExtractionPipeline(db, run_id, llm=llm)
        totals = {"fields": 0, "verified": 0, "failed": 0, "missing": 0}
        for doc in docs:
            if doc.doc_type not in READABLE:
                continue
            report = pipeline.run(doc)
            if not report.outcomes:
                continue
            s = report.summary()
            for key in totals:
                totals[key] += s.get(key, 0)
            _say(f"  {doc.doc_id:16s} {s['fields']:>3} read  "
                 f"{s['verified']:>3} verified  {s['failed']:>3} refused  "
                 f"{s['missing']:>3} not stated")
        _say(f"  {totals['verified']} readings cleared the gate; "
             f"{totals['failed']} were refused and reach no output.")

        # -- 3. conflicts ----------------------------------------------
        _rule("conflicts")
        found = conflicts.scan(db, run_id)
        if not found:
            _say("  No two sources state different values for one field.")
        for c in found:
            _say(f"  {c.field_key}: sources disagree; withheld until a person "
                 f"chooses.")

        # -- 4. the appraisal ------------------------------------------
        _rule("calculation and policy")
        ap = appraisal_mod.build(db, run_id, issuer=ISSUER,
                                 model_name=settings.gemini_model
                                 if use_model else "")
        ok = [m for m in ap.metrics.values() if m.ok]
        _say(f"  {len(ok)} of {len(ap.metrics)} metrics computed in exact "
             f"decimal arithmetic.")
        for m in ap.blocked_metrics:
            _say(f"    blocked  {m.key}: {m.blocked_reason}")
        _say(f"  policy {ap.policy_version} ({ap.policy_hash})")
        for c in ap.checks:
            _say(f"    {c.status.upper():14s} {c.rule_id:22s} {c.reason}")

        # -- 5. the outputs, and the reconciler ------------------------
        _rule("outputs")
        try:
            result = release(db, run_id, reviewer=reviewer)
        except NothingToRelease as exc:
            _say(f"  Refused: {exc}")
            return 1
        rep = result.reconcile
        _say(f"  reconciliation: {rep.summary() if rep else 'not run'}")
        if not result.ok:
            _say("  The workbook did not reconcile, so nothing was released.")
            return 1
        for kind, path in result.files.items():
            _say(f"  {kind:12s} v{result.versions.get(kind, 1)}  {path}")
        _say(f"  {len(result.exceptions.rows)} open exceptions, "
             f"{len(result.exceptions.blocking)} of them blocking.")

        # -- 6. what the run claims about itself -----------------------
        _rule("scorecard")
        card = scorecard.build(db, run_id, ap)
        for m in card.measures:
            value = f"{m.value}%" if m.value is not None else "not measured"
            flag = "" if m.meets_target is None else (
                "  at or above target" if m.meets_target else "  below target")
            _say(f"  {m.title:28s} {value:>14s}  "
                 f"({m.numerator}/{m.denominator}){flag}")
            for caveat in m.caveats:
                _say(f"      - {caveat}")

        chain = audit.verify_chain(db, run_id)
        _rule("audit")
        _say(f"  {chain.detail}")

        db.commit()
        _say()
        _say(f"Run {run_id} is complete. Open the workspace at "
             f"/runs/{run_id}/documents")
        return 0
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.demo",
        description="Build a complete Prospect run from the bundled documents.")
    parser.add_argument("--run", default="run-tonbo-demo",
                        help="the run id to create (default: run-tonbo-demo)")
    parser.add_argument("--model", action="store_true",
                        help="read with Gemini instead of the hand "
                             "annotations; needs GEMINI_API_KEY")
    parser.add_argument("--reviewer", default=settings.default_reviewer,
                        help="the name recorded against every action")
    parser.add_argument("--fresh", action="store_true",
                        help="drop every table first, discarding all runs, "
                             "the document registry and every reviewer "
                             "decision, then rebuild from the documents on "
                             "disk")
    args = parser.parse_args(argv)
    return build(args.run, use_model=args.model, reviewer=args.reviewer,
                 fresh=args.fresh)


if __name__ == "__main__":
    raise SystemExit(main())
