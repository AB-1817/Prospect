"""Build a complete run from the bundled documents, in one command.

    python -m backend.demo

A demonstration should not begin with twenty minutes of clicking, and it
should not begin with a database somebody prepared by hand either -- a seeded
run proves nothing about a pipeline. This builds the real thing: the bundled
documents are registered with their checksums, every field is read, every
reading goes through the verification gate, the conflicts scan runs, the
appraisal is computed, and the four outputs are written and reconciled.

The readings come from the hand annotations unless `--model` is passed, and the
run says so: a case built this way is labelled "seeded" on every screen. Each
annotation goes through the same gate against the same PDFs, and one whose
sentence is not on its cited page is refused as a model's answer would be. What
it buys is a demonstration that does not depend on a network, a quota or a key.
It is not evidence of how well the model reads; `python -m backend.evaluate
--live` measures that.

Pass --model to read with the configured model instead (GROQ_API_KEY, or
GEMINI_API_KEY). Everything downstream is identical.

The last section tries three things that must fail: a figure from the wrong
year, an approval by someone who may not approve, and a release with items
still open.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import select

from backend.config import settings
from backend.db import Base, SessionLocal, engine
from backend.migrate import upgrade
from backend.models.core import DocumentType, Release, Run, User
from backend.services import audit, case, conflicts, decisions, release_control, scorecard
from backend.services.extractor.annotations import AnnotationSource, load_gold_set
from backend.services.extractor.pipeline import ExtractionPipeline
from backend.services.extractor.providers import get_extractor
from backend.services.ingest import ingest_directory
from backend.services.output.release import NothingToRelease, release
from backend.services.policy.engine import load_policy
from backend.users import ensure_demo_users

#: The tiers a field may be read from. A policy extract or an exposure deck is
#: registered and audited, but nothing is extracted from it by the model: both
#: are classified confidential and neither leaves this machine.
READABLE = (DocumentType.RHP, DocumentType.EXCHANGE, DocumentType.ANCHOR,
            DocumentType.RATING, DocumentType.PRICE_BAND_AD,
            DocumentType.RESULTS)

ISSUER = "Tonbo Imaging India Limited"

#: The day the offer opened. Anything published later, the November results
#: among them, is registered but takes no part in the appraisal.
DECISION_DATE = "2026-10-15"


def _say(line: str = "") -> None:
    """Print, surviving a Windows console that cannot encode a rupee sign."""
    sys.stdout.write(line.encode(sys.stdout.encoding or "utf-8", "replace")
                     .decode(sys.stdout.encoding or "utf-8") + "\n")
    sys.stdout.flush()


def _rule(title: str) -> None:
    _say()
    _say(f"-- {title} " + "-" * max(0, 64 - len(title)))


def build(run_id: str, *, use_model: bool, fresh: bool = False,
          decision_date: str = DECISION_DATE, sources_dir: Path | None = None,
          issuer: str = ISSUER) -> int:
    if fresh:
        # The document registry is global and deduped on SHA-256: the same
        # bytes are the same document, and a file already registered is
        # reused rather than classified again. That is right -- a reviewer
        # who corrects a classification must not have it silently undone --
        # but it means a registry built before a classifier fix keeps the
        # old answer forever. Starting over is the honest way to get a
        # clean comparison, and it is explicit rather than automatic
        # because it discards every reviewer decision with it.
        # Accounts are kept, so the passwords people hold still work.
        keep = {"users", "auth_sessions"}
        Base.metadata.drop_all(bind=engine, tables=[
            t for t in Base.metadata.sorted_tables if t.name not in keep])
        _say("Dropped every case. Rebuilding from the documents on disk.")
    upgrade(engine)
    db = SessionLocal()
    try:
        if db.execute(select(Run).where(Run.run_id == run_id)
                      ).scalar_one_or_none():
            _say(f"A run named {run_id!r} already exists. Choose another name "
                 f"with --run, or delete the database to start over.")
            return 2

        sources = sources_dir or settings.sources_dir
        if not sources.exists():
            _say(f"No bundled documents at {sources}. The demo reads the "
                 f"supplied package from data/sources.")
            return 2

        llm = get_extractor() if use_model else AnnotationSource()
        if use_model and not llm.available:
            _say("No model is configured. Set GROQ_API_KEY or GEMINI_API_KEY, or "
                 "run without --model to use the hand annotations.")
            return 2
        # The hand annotations are one issuer's answer key. Pointed at another
        # issuer's documents they match nothing, and every field would come
        # out "not found" for a reason that has nothing to do with the system.
        if not use_model and sources != settings.sources_dir:
            _say(f"{sources} is not the annotated package, and without --model "
                 f"the hand annotations stand in for the reader. They are "
                 f"Tonbo's and would match nothing here. Add --model.")
            return 2
        model_name = llm.model if use_model else ""

        ensure_demo_users(db)
        people = {u.username: u for u in db.execute(select(User)).scalars()}
        reviewer = people["reviewer"]

        policy = load_policy()
        db.add(Run(run_id=run_id, issuer=issuer, stage="documents",
                   policy_hash=policy.hash,
                   model_name=model_name, decision_date=decision_date))
        db.flush()
        audit.record(db, run_id, "run.created", actor=reviewer.display_name,
                     actor_kind="human", subject=issuer,
                     payload={"policy_version": policy.version,
                              "policy_hash": policy.hash,
                              "decision_date": decision_date}, commit=True)

        # -- 1. the registry ------------------------------------------
        _rule("documents")
        docs = ingest_directory(db, run_id, sources,
                                actor=reviewer.display_name)
        for doc in docs:
            _say(f"  {doc.doc_id:16s} {doc.doc_type.value:14s} "
                 f"{doc.page_count:>4} pages  {doc.confidentiality.value:12s} "
                 f"{doc.file_name}")
        _say(f"  {len(docs)} documents, each with a SHA-256 checksum.")

        # -- 2. reading, and the gate ----------------------------------
        _rule("extraction and the verification gate")
        _say(f"  Read live by {model_name}." if use_model else
             "  SEEDED: these readings are hand annotations, not a model's work.")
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
        run = db.execute(select(Run).where(Run.run_id == run_id)).scalar_one()
        ap = case.current(db, run)
        _say(f"  as of {decision_date}: {len(ap.facts)} facts used, "
             f"{len(ap.not_yet_public)} fields held back because their document "
             f"was published later or its date is unknown.")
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
            result = release(db, run_id, reviewer=reviewer.display_name, user=reviewer,
                             issuer=issuer, exposure=case.exposure_for(db, run_id),
                             model_name=model_name)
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

        # -- 7. what the system refuses --------------------------------
        _rule("refusals")
        _refusals(db, run, docs, people)

        chain = audit.verify_chain(db, run_id)
        _rule("audit")
        _say(f"  {chain.detail}")

        db.commit()
        _say()
        _say(f"Run {run_id} is complete. Open the workspace at "
             f"/runs/{run_id}/documents")
        _say(f"Sign-in details: {settings.storage_dir / 'demo_credentials.txt'}")
        return 0
    finally:
        db.close()


def _refusals(db, run: Run, docs: list, people: dict) -> None:
    """Try three things that must not work, and print what stopped each."""
    def verdict(stopped: bool, text: str) -> None:
        _say(f"     {'REFUSED ' if stopped else 'ACCEPTED (this is a defect) '}{text}")

    gold = next((e for e in load_gold_set().asserted
                 if e.key == "pat_fy26"), None)
    rhp = next((d for d in docs if d.doc_type == DocumentType.RHP), None)
    if gold is not None and rhp is not None:
        _say("  1. Offer 727.57 as the FY2026 profit. It is printed on the cited "
             "page, in the FY2025 column.")
        try:
            decisions.check_correction(
                db, run, "pat_fy26", "727.57", gold.unit,
                decisions.Evidence(rhp.id, gold.page, gold.quote))
            verdict(False, "")
        except decisions.Refused as exc:
            verdict(True, str(exc))

    draft = db.execute(select(Release).where(Release.run_id == run.run_id)
                       .order_by(Release.id.desc())).scalars().first()
    for n, who, what in ((2, "reviewer", "The reviewer who prepared the draft "
                                         "tries to approve it."),
                         (3, "approver", "The approver tries to approve while "
                                         "items are still open.")):
        _say(f"  {n}. {what}")
        try:
            release_control.approve(db, run, draft.id, user=people[who],
                                    note="Trying to approve in the demonstration.")
            verdict(False, "")
        except release_control.NotPermitted as exc:
            verdict(True, str(exc))
        except release_control.ReleaseBlocked as exc:
            verdict(True, str(exc))
            for b in exc.blockers[:6]:
                _say(f"       - {b.title}")
            if len(exc.blockers) > 6:
                _say(f"       - and {len(exc.blockers) - 6} more")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.demo",
        description="Build a complete Prospect run from the bundled documents.")
    parser.add_argument("--run", default="run-tonbo-demo",
                        help="the run id to create (default: run-tonbo-demo)")
    parser.add_argument("--model", action="store_true",
                        help="read with the configured model instead of the hand "
                             "annotations; needs GROQ_API_KEY or GEMINI_API_KEY")
    parser.add_argument("--decision-date", default=DECISION_DATE,
                        help="ignore anything published after this date "
                             f"(default: {DECISION_DATE})")
    parser.add_argument("--fresh", action="store_true",
                        help="drop every case first, discarding all runs, "
                             "the document registry and every reviewer "
                             "decision, then rebuild from the documents on "
                             "disk")
    parser.add_argument("--sources", type=Path,
                        help="read another issuer's documents instead of the "
                             "bundled package, e.g. data/issuers/atomberg. "
                             "Needs --model: the hand annotations are Tonbo's")
    parser.add_argument("--issuer", default=ISSUER,
                        help=f"the issuer the run is about (default: {ISSUER})")
    args = parser.parse_args(argv)
    return build(args.run, use_model=args.model, fresh=args.fresh,
                 decision_date=args.decision_date, sources_dir=args.sources,
                 issuer=args.issuer)


if __name__ == "__main__":
    raise SystemExit(main())
