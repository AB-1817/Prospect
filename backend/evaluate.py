"""Measure the system, rather than describe it.

    python -m backend.evaluate                  the gate alone, no model
    python -m backend.evaluate --live           the model and the gate, live
    python -m backend.evaluate --live --only pat_fy26 revenue_fy26

Two questions are asked, and kept apart.

*Does the gate let a wrong figure through?* For every annotated figure that
sits in a table row with neighbours, each neighbour is offered as if it were
the answer, with the genuine row quoted as support. Every one should be
refused. This is the false-acceptance test, and it needs no model.

*Does the model find the right figure?* Each annotated field is read live and
compared with what a person read on the same page. The annotations are used
only to score; nothing from them is shown to the model.

Results go to storage/evaluation/latest.json with the time, the models and
the digest of the answer key. The measurement covers one issuer's documents,
so it says how the system did on this case and no more than that.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.config import settings
from backend.db import Base
from backend.models.core import Confidentiality, ExtractedField, VerificationStatus
from backend.services.extractor import diagnosis
from backend.services.extractor.annotations import GoldEntry, _same, load_gold_set
from backend.services.extractor.contract import Extraction
from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.extractor.verifier import verify
from backend.services.ingest import classify
from backend.services.parser.pdf_parser import build_page_labels, load
from backend.services.parser.pdf_parser import build_page_labels, invert_labels, load

OUT = settings.storage_dir / "evaluation" / "latest.json"


def source_file(entry: GoldEntry) -> Path | None:
    for path in settings.sources_dir.rglob("*.pdf"):
        if entry.document and entry.document.lower() in path.name.lower():
            return path
    return None


def _number(text: str | None) -> Decimal | None:
    s = (text or "").replace(",", "").replace("\u20b9", "").strip()
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


# ---------------------------------------------------------------- the gate

def gate_only() -> dict:
    """Every annotation should pass; every neighbouring figure should not."""
    catalogue, gold = load_catalogue(), load_gold_set()
    loaded: dict[Path, tuple] = {}
    good, good_failed, tried, let_through = 0, [], 0, []
    by_reason: dict[str, int] = {}
    for entry in gold.asserted:
        spec, path = catalogue.by_key(entry.key), source_file(entry)
        if spec is None or path is None:
            continue
        if path not in loaded:
            doc = load(str(path))
            labels = build_page_labels(doc)
            loaded[path] = (doc, labels, invert_labels(labels),
                            list(range(1, doc.page_count + 1)))
        doc, labels, inverse, pages = loaded[path]
        claim = entry.as_extraction()
        result = verify(spec, claim, doc, pages, labels, inverse)
        if not result.passed:
            good_failed.append({"key": entry.key, "reason": result.reason})
            continue
        good += 1
        if not (spec.is_numeric and spec.period):
            continue
        right = _number(entry.value)
        for other in dict.fromkeys((result.cell or {}).get("row_numbers") or []):
            if _number(other) is None or _number(other) == right:
                continue
            tried += 1
            wrong = verify(spec, claim.model_copy(update={"value": other}),
                           doc, pages, labels, inverse)
            if wrong.passed:
                let_through.append({"key": entry.key, "value": other,
                                    "quote": entry.quote})
            else:
                by_reason[wrong.failed_check or "?"] = \
                    by_reason.get(wrong.failed_check or "?", 0) + 1
    return {
        "annotations_passed": good, "annotations_refused": good_failed,
        "wrong_figures_offered": tried, "wrong_figures_accepted": len(let_through),
        "false_acceptance_pct": (f"{100 * len(let_through) / tried:.2f}"
                                 if tried else None),
        "refused_by": by_reason, "accepted": let_through,
    }


# --------------------------------------------------------------- the model

def live(only: list[str] | None = None, say=print) -> dict:
    """Read every annotated field from public documents with the live model."""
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

    wanted: dict[Path, list[GoldEntry]] = {}
    withheld = []
    for entry in load_gold_set().asserted:
        path = source_file(entry)
        if path is None or (only and entry.key not in only):
            continue
        if classify(str(path)).confidentiality != Confidentiality.PUBLIC:
            withheld.append(entry.key)
            continue
        wanted.setdefault(path, []).append(entry)

    rows, calls, cached, started = [], 0, 0, time.perf_counter()
    for path, entries in wanted.items():
        doc: Document = ingest_file(db, "evaluation", path)
        labels = build_page_labels(load(str(path)))
        pipeline = ExtractionPipeline(db, "evaluation", llm=llm)
        for entry in entries:
            t0 = time.perf_counter()
            report = pipeline.run(doc, only=[entry.key])
            if not report.outcomes:
                continue
            calls, cached = calls + report.calls, cached + report.cached
            ef = db.execute(select(ExtractedField).where(
                ExtractedField.field_key == entry.key,
                ExtractedField.document_id == doc.id)
                .order_by(ExtractedField.id.desc())).scalars().first()
            # Was the answer even on a page we showed the model? That is
            # what separates a router miss from a model miss, and it is the
            # first thing to know when coverage is short.
            # The outcome lists pdf indices; the annotation names the page
            # as printed on it. In this prospectus they differ by five, so
            # comparing them directly would call almost everything a router
            # miss.
            shown = [o.pages for o in report.outcomes if o.spec.key == entry.key]
            printed = {labels.get(page, page) for page in (shown[0] if shown else [])}
            on_a_routed_page = (entry.page in printed
                                if printed and entry.page else None)
            row = _judge(entry, ef, on_a_routed_page)
            row["seconds"] = round(time.perf_counter() - t0, 1)
            rows.append(row)
            say(f"{row['outcome']:16s} {entry.key:30s} read {row['read']!r} "
                f"expected {row['expected']!r} {row['reason'][:90]}")
    db.close()

    def n(*outcomes):
        return sum(1 for r in rows if r["outcome"] in outcomes)

    by_stage = diagnosis.summarise([r["stage"] for r in rows])
    by_model: dict[str, int] = {}
    for row in rows:
        name = row.get("model") or "unknown"
        by_model[name] = by_model.get(name, 0) + 1

    ran = len(rows) - n("not_run")
    accepted = n("correct", "wrong_accepted")
    return {
        "provider": type(llm).__name__,
        "model": getattr(llm, "primary", llm).model,
        "answered_by": by_model,
        "where_it_was_lost": by_stage,
        "fell_back": getattr(llm, "failures", []),
        "second_model": llm.second.model if llm.second else None,
        "fields": ran, "not_run": n("not_run"),
        "correct": n("correct"), "wrong_accepted": n("wrong_accepted"),
        "wrong_refused": n("wrong_refused"), "right_refused": n("right_refused"),
        "not_found": n("not_found"),
        "coverage_pct": f"{100 * n('correct') / ran:.1f}" if ran else None,
        "accepted_that_are_right_pct": (
            f"{100 * n('correct') / accepted:.1f}" if accepted else None),
        "seconds": round(time.perf_counter() - started, 1),
        "calls": calls, "from_cache": cached,
        "not_sent_because_not_public": withheld, "rows": rows,
    }


def _judge(entry: GoldEntry, ef: ExtractedField | None,
           on_a_routed_page: bool | None = None) -> dict:
    raw = ef.raw_value if ef else None
    right = raw is not None and _same(_number(entry.value), _number(raw),
                                      entry.value or "", raw)
    reason = (ef.missing_reason or "") if ef else ""
    if ef is None or reason.startswith("the extractor could not be reached"):
        outcome = "not_run"
    elif ef.status == VerificationStatus.VERIFIED:
        outcome = "correct" if right else "wrong_accepted"
    elif ef.status == VerificationStatus.FAILED:
        outcome = "right_refused" if right else "wrong_refused"
    else:
        outcome = "not_found"
    gate = (ef.gate_report or {}) if ef else {}
    where = diagnosis.stage(
        status=ef.status.value.lower() if ef else None,
        failed_check=gate.get("failed_check"),
        missing_reason=(ef.missing_reason if ef else None),
        answer_was_on_a_routed_page=on_a_routed_page,
        found=bool(raw))
    return {"key": entry.key, "outcome": outcome, "read": raw, "stage": where,
            "routed_to_the_answer": on_a_routed_page,
            "expected": entry.value, "page": ef.page if ef else None,
            "model": ef.model_name if ef else None,
            "reason": reason,
            "second_reader": (ef.gate_report or {}).get("second_reader")
            if ef else None}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.evaluate")
    parser.add_argument("--live", action="store_true",
                        help="also read every annotated field with the model")
    parser.add_argument("--only", nargs="*", help="limit the live run to these fields")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not any(settings.sources_dir.rglob("*.pdf")):
        print(f"No documents under {settings.sources_dir}; nothing to measure.")
        return 2

    from backend.services.extractor import routing_eval

    body = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    routing = routing_eval.run()
    body.update({
        "routing": {k: v for k, v in routing.items() if k != "placements"},
        "measured_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "answer_key": load_gold_set().summary(), "issuers": 1,
        "gate": gate_only()})
    g = body["gate"]
    r = body["routing"]["overall"]
    if r.get("fields"):
        print(f"router: the answer page is among the six shown for "
              f"{r['hit@6']:.0%} of {r['fields']} annotated fields "
              f"(hit@1 {r['hit@1']:.0%}, MRR {r['mrr']:.2f})")
    print(f"gate: {g['annotations_passed']} annotated readings accepted, "
          f"{len(g['annotations_refused'])} refused; "
          f"{g['wrong_figures_accepted']} of {g['wrong_figures_offered']} wrong "
          f"neighbouring figures accepted")
    if args.live:
        body["live"] = live(args.only)
        s = {k: v for k, v in body["live"].items() if k != "rows"}
        print(json.dumps(s, indent=1))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(body, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"written to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
