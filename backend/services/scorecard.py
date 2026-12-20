"""The seven measures the system reports about itself.

The evaluation asks for seven numbers. The temptation with a self-reported
number is to define it so that it comes out well, so each measure here
carries three things besides its value: the method, in a sentence anyone can
check; the denominator, spelled out, so that nobody has to guess what was
counted; and a `measured` flag that is false when the system does not have
the evidence to answer.

An unmeasured criterion reports as unmeasured. It does not report as zero,
which would be a claim, and it does not report as a hundred, which would be
a lie. Productivity is the one that cannot be measured from inside the
system at all -- the comparison is against a person doing the work by hand,
and no person's hours are in this database -- so it reports the run's own
elapsed work and nothing else, and says that the baseline has to come from
outside.

Two of these measures deserve their definitions stated plainly here, because
a looser reading of either would flatter us:

Extraction accuracy is agreement with the hand annotations, counted over
every annotated field, and a field the system failed to read counts against
it. It is not "of the fields we returned, how many were right", which would
let the system score well by returning almost nothing.

Numerical accuracy is not a comparison against figures we also computed. It
is the reconciliation report: every formula in the released workbook, read
back out of the saved file and re-derived in Python with Decimal. A cell
that no check could cover is counted as unverified, not as correct.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field as dc_field
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import BASE_DIR, settings
from backend.models.core import (
    AuditEvent,
    Document,
    ExtractedField,
    OutputVersion,
    RunDocument,
    VerificationStatus,
)
from backend.services import claims
from backend.services.audit import verify_chain
from backend.services.engine.appraisal import Appraisal
from backend.services.extractor.annotations import (
    ANNOTATOR,
    GoldSet,
    score as score_gold,
)
from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.output import exception_gen, word_gen
from backend.services.policy import engine as policy_engine

#: The rubric's own thresholds, so a measure can say whether it met the bar
#: it will be judged against rather than leaving that to be worked out.
TARGETS = {
    "extraction_accuracy": Decimal("95"),
    "numerical_accuracy": Decimal("100"),
    "source_traceability": Decimal("100"),
    "policy_compliance": Decimal("100"),
    "output_completeness": Decimal("90"),
    "productivity": Decimal("60"),
    "auditability": Decimal("100"),
}


@dataclass
class Measure:
    """One criterion, with everything needed to check it."""

    key: str
    title: str
    #: Percent, or None when the system cannot answer.
    value: Decimal | None
    numerator: int
    denominator: int
    #: What was counted, in one sentence.
    method: str
    #: The denominator in words, because "out of 48" is not self-explanatory.
    basis: str
    target: Decimal | None = None
    #: Anything that qualifies the number. Shown beside it, never hidden.
    caveats: list[str] = dc_field(default_factory=list)
    detail: dict = dc_field(default_factory=dict)

    @property
    def measured(self) -> bool:
        return self.value is not None

    @property
    def meets_target(self) -> bool | None:
        if self.value is None or self.target is None:
            return None
        return self.value >= self.target

    def to_dict(self) -> dict:
        out = asdict(self)
        out["value"] = f"{self.value:.2f}" if self.value is not None else None
        out["target"] = str(self.target) if self.target is not None else None
        out["measured"] = self.measured
        out["meets_target"] = self.meets_target
        return out


@dataclass
class Scorecard:
    run_id: str
    measures: list[Measure] = dc_field(default_factory=list)
    gold_digest: str = ""
    policy_hash: str = ""
    model_name: str = ""

    def get(self, key: str) -> Measure | None:
        return next((m for m in self.measures if m.key == key), None)

    @property
    def measured(self) -> list[Measure]:
        return [m for m in self.measures if m.measured]

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "gold_digest": self.gold_digest,
            "policy_hash": self.policy_hash,
            "model_name": self.model_name,
            "measures": [m.to_dict() for m in self.measures],
            "measured": len(self.measured),
            "total": len(self.measures),
            "meeting_target": sum(1 for m in self.measures
                                  if m.meets_target is True),
        }


def _pct(num: int, den: int) -> Decimal | None:
    if den <= 0:
        return None
    return (Decimal(num) * 100 / Decimal(den)).quantize(Decimal("0.01"))


# ---------------------------------------------------------------- measures

def _seeded(db: Session, run_id: str) -> bool:
    """Did any reading in this case come from the answer key itself?"""
    return db.execute(select(ExtractedField.id).where(
        ExtractedField.run_id == run_id,
        ExtractedField.model_name == ANNOTATOR).limit(1)).first() is not None


def _is_gold_issuer(db: Session, run_id: str, gold: GoldSet) -> bool:
    """True when the case has at least one document from the gold set, or no
    verified issuer_name contradicting it (so unit fixtures without documents
    still score against the gold set)."""
    gold_files = {e.document for e in gold.entries if e.document}
    doc_names = db.execute(
        select(Document.file_name)
        .join(RunDocument, RunDocument.document_id == Document.id)
        .where(RunDocument.run_id == run_id)
    ).scalars().all()
    if doc_names and any(name in gold_files for name in doc_names):
        return True
    issuer = db.execute(
        select(ExtractedField.raw_value)
        .where(
            ExtractedField.run_id == run_id,
            ExtractedField.field_key == "issuer_name",
            ExtractedField.status == VerificationStatus.VERIFIED,
        )
        .limit(1)
    ).scalar_one_or_none()
    if issuer and "tonbo" not in issuer.lower():
        return False
    if doc_names:
        return False
    return True


def _extraction(db: Session, run_id: str, gold: GoldSet | None) -> Measure:
    if gold is not None and not _is_gold_issuer(db, run_id, gold):
        return Measure(
            key="extraction_accuracy",
            title="Extraction accuracy",
            value=None,
            numerator=0,
            denominator=0,
            method=("A verified reading is compared with the hand annotation of "
                    "the same field. Agreement counts, and so does correctly "
                    "finding nothing where the document states nothing. A field "
                    "the system did not read counts against it."),
            basis="no gold set for this issuer",
            target=TARGETS["extraction_accuracy"],
            caveats=[
                "Not measured: the bundled gold set only covers Tonbo Imaging "
                "India Limited; this case has no hand-annotated gold set."
            ],
        )
    card = score_gold(db, run_id, gold)
    right = len(card.of("agree")) + len(card.of("absent_both"))
    caveats = []
    if card.of("unannotated"):
        caveats.append(
            f"{len(card.of('unannotated'))} verified field(s) have no "
            f"annotation and are therefore not scored either way.")
    if card.of("invented"):
        caveats.append(
            f"{len(card.of('invented'))} field(s) were read where the "
            f"annotation records the document as not stating them.")
    seeded = _seeded(db, run_id)
    if seeded:
        caveats.insert(0, (
            "Not measured: this case was seeded from the same hand annotations "
            "it would be scored against. Run python -m backend.evaluate --live "
            "for the model's own accuracy."))
    return Measure(
        key="extraction_accuracy",
        title="Extraction accuracy",
        value=None if seeded else _pct(right, card.judged),
        numerator=right, denominator=card.judged,
        method=("A verified reading is compared with the hand annotation of "
                "the same field. Agreement counts, and so does correctly "
                "finding nothing where the document states nothing. A field "
                "the system did not read counts against it."),
        basis="every hand-annotated field in the gold set",
        target=TARGETS["extraction_accuracy"],
        caveats=caveats,
        detail=card.summary(),
    )


def _numerical(db: Session, run_id: str) -> Measure:
    """Read from the released workbook's reconciliation, not recomputed here."""
    row = db.execute(
        select(OutputVersion)
        .where(OutputVersion.run_id == run_id, OutputVersion.kind == "working")
        .order_by(OutputVersion.version.desc())
    ).scalars().first()
    if row is None or not row.reconcile_report:
        return Measure(
            key="numerical_accuracy", title="Numerical accuracy",
            value=None, numerator=0, denominator=0,
            method=("Every formula in the released workbook is read back out "
                    "of the saved file and re-derived in Python with Decimal "
                    "arithmetic. The two must agree exactly."),
            basis="formula cells in the released IPO Working",
            target=TARGETS["numerical_accuracy"],
            caveats=["No workbook has been released for this run, so there "
                     "is nothing to reconcile against."],
        )
    rep = row.reconcile_report
    checked = int(rep.get("checked") or 0)
    matched = int(rep.get("matched") or 0)
    caveats = []
    for name, label in (("unverifiable", "cell(s) the checker could not "
                                         "evaluate"),
                        ("unchecked_formulas", "formula cell(s) with no "
                                               "check at all")):
        n = len(rep.get(name) or [])
        if n:
            caveats.append(f"{n} {label}; counted as unverified, not as correct.")
    return Measure(
        key="numerical_accuracy", title="Numerical accuracy",
        value=_pct(matched, checked), numerator=matched, denominator=checked,
        method=("Every formula in the released workbook is read back out of "
                "the saved file and re-derived in Python with Decimal "
                "arithmetic. A single divergence refuses the release."),
        basis=f"formula cells in IPO Working v{row.version}",
        target=TARGETS["numerical_accuracy"],
        caveats=caveats,
        detail={"version": row.version, "status": rep.get("status"),
                "divergences": rep.get("divergences") or []},
    )


def _traceability(ap: Appraisal) -> Measure:
    """Every figure an output may print must name its page and its sentence."""
    cited = unsourced = 0
    missing: list[str] = []
    for fact in ap.facts.values():
        if fact.origin == "reviewer":
            # A reviewer's choice is traceable to the person and the reason,
            # which is a different kind of provenance but not a weaker one.
            cited += 1
            continue
        if fact.page is not None and fact.quote:
            cited += 1
        else:
            unsourced += 1
            missing.append(fact.key)
    total = cited + unsourced
    return Measure(
        key="source_traceability", title="Source traceability",
        value=_pct(cited, total), numerator=cited, denominator=total,
        method=("Each fact available to the outputs is checked for a cited "
                "page and the quoted sentence behind it. The verification "
                "gate blocks anything without both, so this measures that "
                "the gate held."),
        basis="facts the outputs are allowed to use",
        target=TARGETS["source_traceability"],
        caveats=([f"untraced: {', '.join(missing)}"] if missing else []),
        detail={"reviewer_decisions": sum(1 for f in ap.facts.values()
                                          if f.origin == "reviewer")},
    )


def _compliance(ap: Appraisal) -> Measure:
    """A check that reached a conclusion, not a check that happened to pass.

    Compliance here is deliberately not "how many rules passed". A failed
    rule is the system working; counting it against us would reward a tool
    that looked the other way.

    What is counted is whether each rule reached a conclusion the policy
    file itself defines -- pass, fail, or conditional. Two statuses are not
    conclusions. A blocked rule rests on an input that did not clear
    verification. A rule held for manual review has an input the documents
    never gave, and the deck's fourth promise is that no conclusion is
    drawn under that kind of uncertainty. Both are reported as open, with
    the rule named, rather than folded into the numerator.
    """
    open_statuses = (policy_engine.BLOCKED, policy_engine.MANUAL_REVIEW)
    concluded = [c for c in ap.checks if c.status not in open_statuses]
    held = [c for c in ap.checks if c.status in open_statuses]
    by_status: dict[str, int] = {}
    for c in ap.checks:
        by_status[c.status] = by_status.get(c.status, 0) + 1
    caveats = []
    for c in held:
        caveats.append(f"{c.rule_id} ({c.clause}) is {c.status}: {c.reason}")
    return Measure(
        key="policy_compliance", title="Policy checks concluded",
        value=_pct(len(concluded), len(ap.checks)),
        numerator=len(concluded), denominator=len(ap.checks),
        method=("Each rule in the policy file is evaluated against the "
                "verified facts. A rule counts as concluded when it reaches "
                "pass, fail or conditional. A rule whose input did not clear "
                "verification, or which the documents never supplied, is "
                "reported as open and held for a person."),
        basis="rules in the policy file applicable to this issue",
        target=TARGETS["policy_compliance"],
        caveats=caveats,
        detail={"by_status": by_status, "policy_hash": ap.policy_hash,
                "policy_version": ap.policy_version,
                "open": [c.rule_id for c in held]},
    )


def _completeness(db: Session, run_id: str, ap: Appraisal) -> Measure:
    """How much of the note and the working is filled from verified data.

    A section carrying "not available in sources" counts as incomplete even
    though the note handles it properly, because the measure is about what
    the documents yielded, not about how gracefully we reported the gap.
    """
    catalogue = load_catalogue()
    critical = [s.key for s in catalogue if s.is_critical]
    have_critical = sum(1 for k in critical if k in ap.facts)
    metrics_ok = sum(1 for m in ap.metrics.values() if m.ok)
    ledger = claims.build(ap)
    narrative = len(word_gen.NARRATIVE_SECTIONS)
    written = len({c.section for c in ledger.claims if c.ok})

    num = have_critical + metrics_ok
    den = len(critical) + len(ap.metrics)
    missing = [k for k in critical if k not in ap.facts]
    caveats = [f"{written} of {narrative} narrative section(s) carry sentences "
               f"bound to verified evidence; the rest are left for an analyst. "
               f"Narrative is not counted in this figure either way."]
    if ledger.blocked:
        caveats.append(
            f"{len(ledger.blocked)} proposed sentence(s) were blocked for "
            f"stating a figure their evidence does not carry")
    if missing:
        caveats.append(f"critical fields not found: {', '.join(missing)}")
    if ap.blocked_metrics:
        caveats.append(
            f"{len(ap.blocked_metrics)} metric(s) blocked by a guard: "
            + ", ".join(m.key for m in ap.blocked_metrics))
    return Measure(
        key="output_completeness", title="Output completeness",
        value=_pct(num, den), numerator=num, denominator=den,
        method=("Every field the catalogue marks critical, plus every metric "
                "the engine is asked to compute, is counted as complete only "
                "when it is populated from a verified source or a guard-free "
                "calculation."),
        basis="critical catalogue fields and engine metrics",
        target=TARGETS["output_completeness"],
        caveats=caveats,
        detail={"critical_fields": f"{have_critical}/{len(critical)}",
                "metrics": f"{metrics_ok}/{len(ap.metrics)}"},
    )


def _productivity(db: Session, run_id: str) -> Measure:
    """What the system did, with no claim about what a person would take.

    The rubric asks for a reduction against a manual first draft. That
    baseline is a measurement of people, not of software, so the system
    will not invent one. It reports the work it performed and leaves the
    comparison to be made against a timing the team records by hand.
    """
    fields = db.execute(
        select(ExtractedField).where(ExtractedField.run_id == run_id)
    ).scalars().all()
    verified = [f for f in fields if f.status == VerificationStatus.VERIFIED]
    events = db.execute(
        select(AuditEvent).where(AuditEvent.run_id == run_id)
        .order_by(AuditEvent.seq)
    ).scalars().all()
    # From the first event to the release that run produced. Taking the
    # last event instead counted everything done to the case afterwards --
    # a reviewer's correction a day later, a second extraction pass that
    # evening -- and called it machine time.
    elapsed = None
    released = next((e for e in events if e.action == "output.generated"), None)
    if len(events) >= 2:
        end = released.at if released is not None else events[-1].at
        elapsed = round(max(0.0, (end - events[0].at).total_seconds()), 1)
    baseline = manual_baseline()
    human = sum(_minutes(t.get("minutes")) for t in baseline.get("tasks") or [])
    machine = (elapsed or 0) / 60
    value = caveats = None
    detail = {"verified_readings": len(verified),
              "fields_attempted": len(fields),
              "audit_events": len(events),
              "machine_seconds": elapsed,
              "machine_seconds_measured_to": ("the first release"
                                              if released is not None
                                              else "the last recorded event"),
              "manual_minutes": human or None,
              "timed_by": baseline.get("timed_by") or None,
              "timed_on": baseline.get("timed_on") or None,
              "scope": " ".join(str(baseline.get("scope") or "").split()) or None}

    seeded = _seeded(db, run_id)
    if baseline.get("measured") and human > 0 and seeded:
        # The same rule as extraction accuracy. A seeded run did not read
        # the document at all, so its elapsed time is the time to replay
        # annotations, and comparing that with a person reading 554 pages
        # would produce a number flattering to the point of dishonesty.
        caveats = ["Not measured on this run: the readings were seeded from "
                   "the hand annotations, so the run's elapsed time is the "
                   "time to replay them, not the time to read the document. "
                   "Run with --model and time the same scope.",
                   f"A manual timing of {human:.0f} minutes is on file, "
                   f"waiting for a live run to compare against."]
        method = ("A person timed the same work by hand. The comparison is "
                  "held until a run that actually read the document, "
                  "because a seeded run's time is not the system's time.")
    elif baseline.get("measured") and human > 0:
        saved = max(0.0, human - machine)
        value = (Decimal(saved * 100 / human).quantize(Decimal("0.01"))
                 if human else None)
        caveats = [f"Timed by {baseline.get('timed_by') or 'the team'}"
                   + (f" on {baseline['timed_on']}" if baseline.get("timed_on")
                      else "")
                   + f": {human:.0f} minutes by hand against "
                     f"{machine:.1f} minutes of machine time.",
                   "The machine time is the run's own audit trail, start to "
                   "end. It excludes the reviewer's reading, which this "
                   "comparison does not attempt to replace."]
        caveats += [" ".join(str(c).split()) for c in baseline.get("caveats") or []]
        method = ("A person timed the same work by hand and the figure was "
                  "entered in data/manual_baseline.yaml. The reduction is "
                  "that timing against the run's own elapsed time, and both "
                  "numbers are shown rather than only the ratio.")
    else:
        caveats = ["Not measured. A manual baseline has to be timed by the "
                   "team and entered in data/manual_baseline.yaml; the file "
                   "says how. No baseline is assumed, and none is estimated."]
        method = ("The system records the readings it produced and the time "
                  "it took. The reduction the rubric asks for is measured "
                  "against a human drafting the same note, which this system "
                  "cannot observe and will not estimate.")

    return Measure(
        key="productivity", title="Productivity",
        value=value, numerator=len(verified), denominator=len(fields),
        method=method,
        basis=("a timed manual draft against this run" if value is not None
               else "readings produced in this run"),
        target=TARGETS["productivity"],
        caveats=caveats,
        detail=detail,
    )


BASELINE = BASE_DIR / "backend" / "data" / "manual_baseline.yaml"


def manual_baseline() -> dict:
    """The team's own timing, if they have recorded one.

    An authorised or updated timing can be dropped at
    storage/manual_baseline.yaml, which git ignores, and is used in
    preference -- the same arrangement as the bank position.
    """
    import yaml

    override = Path(settings.storage_dir) / "manual_baseline.yaml"
    path = override if override.exists() else BASELINE
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return {}


def _minutes(value) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def _auditability(db: Session, run_id: str, ap: Appraisal) -> Measure:
    chain = verify_chain(db, run_id)
    exceptions = exception_gen.collect(db, run_id, ap)
    method = ("Every system and reviewer action is appended to a log in "
              "which each event seals the hash of the one before it. The "
              "whole chain is recomputed and every hash must match.")
    if chain.length == 0:
        # An empty chain verifies trivially. Reporting that as a hundred
        # would award full marks for having done nothing.
        return Measure(
            key="auditability", title="Auditability", value=None,
            numerator=0, denominator=0, method=method,
            basis="events in this run's audit log",
            target=TARGETS["auditability"],
            caveats=["No action has been logged for this run yet, so there "
                     "is no chain to verify."],
            detail={"events": 0, "intact": None})
    return Measure(
        key="auditability", title="Auditability",
        value=Decimal(100) if chain.intact else Decimal(0),
        numerator=chain.length if chain.intact else 0,
        denominator=chain.length,
        method=method,
        basis="events in this run's audit log",
        target=TARGETS["auditability"],
        caveats=([f"chain broken at event {chain.broken_at}"]
                 if not chain.intact else []),
        detail={"events": chain.length, "intact": chain.intact,
                "open_exceptions": len(exceptions.rows),
                "blocking_exceptions": len(exceptions.blocking)},
    )


def build(db: Session, run_id: str, appraisal: Appraisal,
          gold: GoldSet | None = None) -> Scorecard:
    """Assemble all seven measures for one run."""
    card = Scorecard(run_id=run_id, policy_hash=appraisal.policy_hash,
                     model_name=appraisal.model_name)
    card.measures = [
        _extraction(db, run_id, gold),
        _numerical(db, run_id),
        _traceability(appraisal),
        _compliance(appraisal),
        _completeness(db, run_id, appraisal),
        _productivity(db, run_id),
        _auditability(db, run_id, appraisal),
    ]
    extraction = card.get("extraction_accuracy")
    if extraction is not None:
        card.gold_digest = str(extraction.detail.get("gold_digest") or "")
    return card
