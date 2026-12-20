"""The appraisal: everything the outputs are allowed to see.

This is the single place where verified readings, reviewer decisions,
calculations and policy results are assembled. An output generator asks the
appraisal for facts and metrics; it never reaches into the database itself,
and it cannot therefore reach around the verification gate.

Three rules are enforced here rather than hoped for downstream:

* Only a VERIFIED extraction becomes a fact.
* An unresolved conflict withholds the field. Two readings that disagree
  produce no fact at all, so no output can quietly pick one.
* A metric whose inputs are absent is blocked with the names of what was
  missing. It is never omitted, because an omission reads as "not relevant"
  and a block reads as "not established".
"""

from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from decimal import Decimal, InvalidOperation
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.core import (
    Conflict,
    Document,
    ExtractedField,
    FieldDecision,
    Run,
    VerificationStatus,
)
from backend.services.engine import calc
from backend.services.engine.calc import Input, MetricResult
from backend.services.engine.units import INR, INR_CRORE, PERCENT, SHARES, TIMES
from backend.services.exposure import ExposurePosition
from backend.services.policy.engine import PolicyEngine, Value


@dataclass
class Fact:
    """One value an output may use, with where it came from."""

    key: str
    label: str
    value: Decimal | None
    text: str | None
    unit: str | None
    period: str | None
    source_doc: str = ""
    source_type: str = ""
    page: int | None = None
    quote: str = ""
    bbox: dict | None = None
    origin: str = "extracted"        # extracted | reviewer
    reviewer: str = ""
    rationale: str = ""
    field_id: int | None = None
    document_id: int | None = None
    checksum: str = ""
    published_on: str | None = None
    #: What the page says about the cell: row, column, period, basis.
    cell: dict | None = None

    @property
    def basis(self) -> str | None:
        return (self.cell or {}).get("basis")

    @property
    def citation(self) -> str:
        if self.origin == "reviewer":
            return (f"Reviewer decision by {self.reviewer}"
                    + (f", {self.source_doc} p.{self.page}" if self.page else ""))
        if self.page is None:
            return self.source_doc or "source not recorded"
        return f"{self.source_doc} p.{self.page}"

    @property
    def comment(self) -> str:
        """The text that travels into an Excel cell comment or a footnote."""
        head = f"Source: {self.citation}"
        if self.quote:
            head += f'\nQuote: "{self.quote.strip()[:240]}"'
        if self.origin == "reviewer" and self.rationale:
            head += f"\nRationale: {self.rationale}"
        return head

    def to_dict(self) -> dict:
        return {
            "key": self.key, "label": self.label,
            "value": str(self.value) if self.value is not None else None,
            "text": self.text, "unit": self.unit, "period": self.period,
            "source_doc": self.source_doc, "source_type": self.source_type,
            "page": self.page, "quote": self.quote, "bbox": self.bbox,
            "origin": self.origin, "reviewer": self.reviewer,
            "rationale": self.rationale, "citation": self.citation,
            "field_id": self.field_id, "document_id": self.document_id,
            "checksum": self.checksum, "published_on": self.published_on,
            "basis": self.basis, "cell": self.cell,
        }


@dataclass
class Appraisal:
    run_id: str
    issuer: str = ""
    facts: dict[str, Fact] = dc_field(default_factory=dict)
    metrics: dict[str, MetricResult] = dc_field(default_factory=dict)
    checks: list = dc_field(default_factory=list)
    withheld: dict[str, str] = dc_field(default_factory=dict)   # key -> why
    exposure: ExposurePosition | None = None
    policy_version: str = ""
    policy_hash: str = ""
    model_name: str = ""
    #: The decision date, and what it kept out: field key -> why.
    as_of: str | None = None
    not_yet_public: dict[str, str] = dc_field(default_factory=dict)

    # ------------------------------------------------------------ accessors

    def fact(self, key: str) -> Fact | None:
        return self.facts.get(key)

    def value(self, key: str) -> Decimal | None:
        f = self.facts.get(key)
        return f.value if f else None

    def text(self, key: str) -> str | None:
        f = self.facts.get(key)
        if not f:
            return None
        return f.text if f.text is not None else (str(f.value) if f.value is not None else None)

    def metric(self, key: str) -> MetricResult | None:
        return self.metrics.get(key)

    def check(self, rule_id: str):
        for c in self.checks:
            if c.rule_id == rule_id:
                return c
        return None

    @property
    def blocked_metrics(self) -> list[MetricResult]:
        return [m for m in self.metrics.values() if not m.ok]

    def coverage(self, keys: Iterable[str]) -> tuple[int, int]:
        keys = list(keys)
        return sum(1 for k in keys if k in self.facts), len(keys)

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id, "issuer": self.issuer,
            "facts": {k: v.to_dict() for k, v in self.facts.items()},
            "metrics": {k: v.to_dict() for k, v in self.metrics.items()},
            "checks": [c.to_dict() for c in self.checks],
            "withheld": dict(self.withheld),
            "exposure": self.exposure.to_dict() if self.exposure else None,
            "policy_version": self.policy_version, "policy_hash": self.policy_hash,
            "model_name": self.model_name, "as_of": self.as_of,
            "not_yet_public": dict(self.not_yet_public),
        }


# --------------------------------------------------------------- assembling

def _dec(v) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _exact(ef: ExtractedField) -> Decimal | None:
    """The stored Decimal, read from the text column rather than the float.

    The float is present for the database's benefit; reading it back would
    reintroduce exactly the rounding this system exists to avoid.
    """
    if ef.canonical_text:
        return _dec(ef.canonical_text)
    if ef.canonical_value is not None:
        return _dec(repr(ef.canonical_value))
    return _dec(ef.value_num) if ef.value_num is not None else None


def admissible(doc: Document | None, as_of: str | None) -> tuple[bool, str]:
    """May a decision taken on `as_of` rest on this document?"""
    if not as_of:
        return True, ""
    if doc is None:
        return False, "it names no source document, so its date is unknown"
    if not doc.published_on:
        return False, (f"the publication date of {doc.file_name} is unknown; a "
                       f"reviewer must record it before it can be used as of {as_of}")
    if doc.published_on > as_of:
        return False, (f"{doc.file_name} was published on {doc.published_on}, "
                       f"after the decision date {as_of}")
    return True, ""


def collect_facts(db: Session, run_id: str, as_of: str | None = None,
                  not_yet_public: dict[str, str] | None = None,
                  ) -> tuple[dict[str, Fact], dict[str, str]]:
    """Verified readings and reviewer decisions, with conflicts withheld.

    With a decision date, only documents already public on that date are
    consulted. A later or undated document contributes nothing: no fact, no
    side of a conflict, and no support for a decision.
    """
    withheld: dict[str, str] = {}
    late = not_yet_public if not_yet_public is not None else {}

    rows = db.execute(
        select(ExtractedField, Document)
        .outerjoin(Document, ExtractedField.document_id == Document.id)
        .where(ExtractedField.run_id == run_id,
               ExtractedField.status == VerificationStatus.VERIFIED)
        .order_by(ExtractedField.pass_index, ExtractedField.id)
    ).all()
    allowed: set[int] = set()
    for ef, doc in rows:
        ok, why = admissible(doc, as_of)
        if ok:
            allowed.add(ef.id)
        else:
            late.setdefault(ef.field_key, why)

    open_conflicts = db.execute(
        select(Conflict).where(Conflict.run_id == run_id, Conflict.resolved.is_(False))
    ).scalars().all()
    for c in open_conflicts:
        if as_of and c.candidates:
            live = {str(x.get("canonical_value") or x.get("value"))
                    for x in c.candidates
                    if x.get("field_id") is None or x.get("field_id") in allowed}
            if len(live) < 2:
                continue
        withheld[c.field_key] = (
            f"{len(c.candidates)} sources disagree and no one has chosen; "
            f"the field is withheld rather than guessed"
        )

    facts: dict[str, Fact] = {}
    for ef, doc in rows:
        if ef.id not in allowed or ef.field_key in withheld or ef.field_key in facts:
            continue
        facts[ef.field_key] = _fact(ef, doc)

    # A decision outranks a reading, and resolves whatever was withheld.
    decisions = db.execute(
        select(FieldDecision).where(FieldDecision.run_id == run_id,
                                    FieldDecision.superseded.is_(False))
        .order_by(FieldDecision.decided_at, FieldDecision.id)
    ).scalars().all()
    for d in decisions:
        chosen = db.get(ExtractedField, d.chosen_field_id) if d.chosen_field_id else None
        doc_id = chosen.document_id if chosen else d.evidence_document_id
        doc = db.get(Document, doc_id) if doc_id else None
        ok, why = admissible(doc, as_of)
        if not ok:
            if d.field_key not in facts:
                late.setdefault(d.field_key, why)
            continue
        if chosen:
            fact = _fact(chosen, doc)
        else:
            base = facts.get(d.field_key)
            cell = (d.evidence_report or {}).get("cell") or None
            fact = Fact(
                key=d.field_key, label=base.label if base else d.field_key,
                value=_dec(d.canonical_text if d.canonical_text is not None
                           else d.override_value),
                text=d.override_value, unit=d.override_unit,
                period=base.period if base else (cell or {}).get("period"),
                source_doc=doc.file_name if doc else "",
                source_type=doc.doc_type.value if doc else "",
                page=d.evidence_page, quote=d.evidence_quote or "",
                bbox=d.evidence_bbox, cell=cell,
                document_id=doc.id if doc else None,
                checksum=doc.checksum_sha256 if doc else "",
                published_on=doc.published_on if doc else None,
            )
        fact.origin, fact.reviewer, fact.rationale = "reviewer", d.reviewer, d.rationale
        facts[d.field_key] = fact
        withheld.pop(d.field_key, None)

    for key in facts:
        late.pop(key, None)
    return facts, withheld


def _fact(ef: ExtractedField, doc: Document | None) -> Fact:
    return Fact(
        key=ef.field_key, label=ef.label, value=_exact(ef), text=ef.raw_value,
        unit=ef.canonical_unit or ef.unit, period=ef.period,
        source_doc=doc.file_name if doc else "",
        source_type=doc.doc_type.value if doc else "",
        page=ef.page, quote=ef.quote or "", bbox=ef.bbox, field_id=ef.id,
        document_id=doc.id if doc else None,
        checksum=doc.checksum_sha256 if doc else "",
        published_on=doc.published_on if doc else None,
        cell=(ef.gate_report or {}).get("cell"),
    )


def _note_mixed_basis(facts: dict[str, Fact],
                      metrics: dict[str, MetricResult]) -> None:
    """Say so when one measure spans consolidated and standalone figures."""
    for m in metrics.values():
        bases = {i.key: facts[i.key].basis for i in m.inputs
                 if i.key in facts and facts[i.key].basis}
        if len(set(bases.values())) > 1:
            warning = ("Mixed accounting basis: "
                       + ", ".join(f"{k} is {v}" for k, v in sorted(bases.items()))
                       + ". The comparison is indicative only.")
            m.note = f"{m.note} {warning}".strip()


# ----------------------------------------------------------------- metrics

def _input(facts: dict[str, Fact], key: str) -> Input | None:
    f = facts.get(key)
    if f is None or f.value is None:
        return None
    return Input(key=key, value=f.value, unit=f.unit or "", source=f.citation,
                 page=f.page, period=f.period)


def _blocked(key: str, label: str, missing: list[str]) -> MetricResult:
    names = ", ".join(missing)
    return MetricResult(
        key, label, None, "", "", [],
        blocked_reason=(f"no verified value for {names}; the metric is not "
                        f"computed rather than estimated"),
    )


def _need(facts: dict[str, Fact], *keys: str) -> tuple[list[Input], list[str]]:
    got, missing = [], []
    for k in keys:
        i = _input(facts, k)
        if i is None:
            missing.append(k)
        else:
            got.append(i)
    return got, missing


def _fresh_issue(facts: dict[str, Fact]) -> tuple[Input | None, str]:
    """The fresh issue, read where stated and derived only where proved nil.

    A prospectus for a pure offer for sale will not write the fresh issue as
    zero. A pure OFS cover page may print "Not applicable" in the fresh issue
    column, and printed page 84 says the company receives no part of the
    proceeds. Neither is a number, and a numeric field must not be
    annotated from the words "Not applicable" -- so the extractor records
    the field as absent, which is correct.

    Left there, the issue size would be blocked: the headline figure of the
    whole note withheld because the document declined to print a zero it had
    already stated in prose. That is the gate being pedantic rather than
    careful.

    So there is one derivation, and only one. The prospectus states, in a
    single line, the number of equity shares outstanding *prior to* and
    *after* the offer. When both are verified and equal, the document has
    itself proved that no new share is created -- the fresh issue is nil,
    and the proof is two cited figures, not an assumption. If the two
    disagree, or either is missing, nothing is derived and the metric stays
    blocked. The derived input carries both citations, so the lineage in the
    workbook and the note shows exactly why the zero is allowed to stand.
    """
    direct = _input(facts, "fresh_issue_shares")
    if direct is not None:
        return direct, ""
    pre, post = _input(facts, "pre_issue_shares"), _input(facts, "post_issue_shares")
    if pre is None or post is None or pre.value != post.value:
        return None, ""
    return (
        Input("fresh_issue_shares", Decimal(0), SHARES,
              f"derived: {pre.source}; {post.source}", page=pre.page),
        (f"No fresh issue. The share count is unchanged across the offer "
         f"({pre.value:,.0f} before and after), so no new share is created. "
         f"Derived from pre_issue_shares and post_issue_shares, not read as "
         f"a figure: the prospectus prints the fresh issue as "
         f'"Not applicable" rather than as a number.'),
    )


def compute_metrics(facts: dict[str, Fact]) -> dict[str, MetricResult]:
    """Every metric the working and the note need, in dependency order."""
    out: dict[str, MetricResult] = {}

    def put(m: MetricResult) -> MetricResult:
        out[m.key] = m
        return m

    def run(key: str, label: str, needs: tuple[str, ...], fn):
        got, missing = _need(facts, *needs)
        if missing:
            return put(_blocked(key, label, missing))
        return put(fn(*got))

    # --- issue geometry -----------------------------------------------
    fresh, fresh_note = _fresh_issue(facts)
    got, missing = _need(facts, "offer_for_sale_shares", "price_band_upper")
    if fresh is None:
        missing = ["fresh_issue_shares"] + missing
    if missing:
        put(_blocked("issue_size", "Issue size at the cap price", missing))
        put(_blocked("total_issue_shares", "Total issue shares", missing))
    else:
        ofs, price = got
        total = Input("total_issue_shares", fresh.value + ofs.value, SHARES,
                      f"{fresh.source}; {ofs.source}")
        put(MetricResult(
            "total_issue_shares", "Total issue shares", total.value, SHARES,
            "fresh_issue_shares + offer_for_sale_shares", [fresh, ofs],
            note=fresh_note))
        put(calc.m_issue_size(total, price))

    got, missing = _need(facts, "offer_for_sale_shares", "price_band_lower")
    if fresh is not None and not missing:
        ofs, lower = got
        total = Input("total_issue_shares", fresh.value + ofs.value, SHARES, "")
        m = calc.m_issue_size(total, lower)
        m.key, m.label = "issue_size_lower", "Issue size at the floor price"
        put(m)

    # --- market capitalisation ----------------------------------------
    for band, price_key in (("upper", "price_band_upper"), ("lower", "price_band_lower")):
        got, missing = _need(facts, "post_issue_shares", price_key)
        if missing:
            put(_blocked(f"market_cap_{band}",
                         f"Market capitalisation, {band} band", missing))
        else:
            shares, price = got
            put(calc.m_market_cap(shares, price, band))

    # --- valuation ------------------------------------------------------
    for band, price_key in (("upper", "price_band_upper"), ("lower", "price_band_lower")):
        got, missing = _need(facts, price_key, "diluted_eps_fy26")
        if missing:
            put(_blocked(f"pe_{band}", f"P/E at the {band} band", missing))
        else:
            price, eps = got
            m = calc.m_pe(price, eps)
            m.key, m.label = f"pe_{band}", f"P/E at the {band} band"
            put(m)

    run("price_to_book", "Price to book at the cap price",
        ("price_band_upper", "nav_per_share_fy26"), calc.m_price_to_book)

    # --- profitability ---------------------------------------------------
    run("pat_margin_fy26", "PAT margin, FY2026", ("pat_fy26", "revenue_fy26"),
        lambda p, r: calc.m_margin(p, r, "PAT margin, FY2026", "pat_margin_fy26"))
    run("ebitda_margin_fy26", "EBITDA margin, FY2026",
        ("ebitda_fy26", "revenue_fy26"),
        lambda e, r: calc.m_margin(e, r, "EBITDA margin, FY2026", "ebitda_margin_fy26"))
    run("revenue_growth_fy26", "Revenue growth, FY2025 to FY2026",
        ("revenue_fy26", "revenue_fy25"),
        lambda c, p: calc.m_growth(c, p, "revenue_growth_fy26",
                                   "Revenue growth, FY2025 to FY2026"))
    run("pat_growth_fy26", "PAT growth, FY2025 to FY2026",
        ("pat_fy26", "pat_fy25"),
        lambda c, p: calc.m_growth(c, p, "pat_growth_fy26",
                                   "PAT growth, FY2025 to FY2026"))
    run("revenue_cagr_3y", "Revenue CAGR, FY2024 to FY2026",
        ("revenue_fy26", "revenue_fy24"),
        lambda l, e: calc.m_cagr(l, e, 2, "revenue_cagr_3y",
                                 "Revenue CAGR, FY2024 to FY2026"))
    run("debt_to_equity", "Debt to equity, FY2026",
        ("total_debt_fy26", "net_worth_fy26"), calc.m_debt_to_equity)
    run("ronw", "Return on net worth, FY2026",
        ("pat_fy26", "net_worth_fy26"), calc.m_ronw)

    # --- the book ---------------------------------------------------------
    issue = out.get("issue_size")
    anchor_value = _input(facts, "anchor_total_value")
    if anchor_value is None:
        put(_blocked("anchor_share", "Anchor share of the issue",
                     ["anchor_total_value"]))
    elif issue is None or not issue.ok:
        put(_blocked("anchor_share", "Anchor share of the issue",
                     ["issue size (itself blocked)"]))
    else:
        whole = Input("issue_size", issue.value, INR_CRORE, "system calculation")
        put(calc.m_share_of(anchor_value, whole, "anchor_share",
                            "Anchor share of the issue"))

    # --- policy inputs -----------------------------------------------------
    got, missing = _need(facts, "post_issue_shares", "promoter_holding_post")
    if missing:
        put(_blocked("free_float_pct", "Post-issue free float", missing))
    else:
        put(calc.m_free_float(*got))

    got, missing = _need(facts, "post_issue_shares", "price_band_upper")
    if missing:
        put(_blocked("one_pct_shares", "1% of post-issue capital", missing))
    else:
        put(calc.m_one_percent_of_capital(*got))

    price = _input(facts, "price_band_upper")
    if price is None:
        put(_blocked("stop_loss_trigger", "Stop-loss trigger", ["price_band_upper"]))
    else:
        put(calc.m_stop_loss(price))

    return out


# ------------------------------------------------------------------ policy

#: Which appraisal value feeds which policy rule input.
POLICY_FROM_METRIC = {
    "market_cap_upper": "market_cap_upper",
    "free_float_pct": "free_float_pct",
    "stop_loss_trigger": "stop_loss_trigger",
    "one_pct_shares": "one_pct_shares",
}
POLICY_FROM_FACT = {
    "credit_rating": "credit_rating",
    "pat_fy24": "pat_fy24",
    "pat_fy25": "pat_fy25",
    "pat_fy26": "pat_fy26",
    "pat_q1fy27": "pat_q1fy27",
}


def _exposure_values(exposure: ExposurePosition | None) -> dict[str, Value]:
    """Aggregate exposure headroom, offered as context and nothing more.

    The internal ceiling is a percentage of a net worth the slide does not
    state, so the headroom is a range. The conservative end of that range is
    what is offered here: understating available headroom can only make a
    check stricter, while overstating it could let an exposure through.
    """
    if exposure is None:
        return {}
    band = exposure.headroom_cr("internal")
    if band is None:
        return {}
    low, high = band
    return {"capital_market_headroom": Value(
        key="capital_market_headroom", value=low.quantize(Decimal("0.01")),
        unit="INR_CRORE", verified=False,
        source=exposure.source_document,
        note=(f"aggregate headroom under the internal ceiling, as at "
              f"{exposure.as_of or 'the stated date'}: between "
              f"{low.quantize(Decimal('0.01'))} and "
              f"{high.quantize(Decimal('0.01'))} Cr. The lower bound is "
              f"reported. This is the whole capital-market book, not this "
              f"group's exposure, and it does not answer the rule"))}


def policy_values(facts: dict[str, Fact],
                  metrics: dict[str, MetricResult]) -> dict[str, Value]:
    """Translate the appraisal into policy inputs.

    A calculated metric is verified only if every input it consumed was
    verified -- which, since facts contain nothing else, is true by
    construction for any metric that computed at all.
    """
    values: dict[str, Value] = {}

    for metric_key, policy_key in POLICY_FROM_METRIC.items():
        m = metrics.get(metric_key)
        if m is None:
            continue
        values[policy_key] = Value(
            key=policy_key, value=m.value if m.ok else None, unit=m.unit,
            verified=m.ok, source="system calculation",
            note=m.note or (m.blocked_reason or ""),
        )

    for fact_key, policy_key in POLICY_FROM_FACT.items():
        f = facts.get(fact_key)
        if f is None:
            continue
        values[policy_key] = Value(
            key=policy_key,
            value=f.value if f.value is not None else f.text,
            unit=f.unit, verified=True, source=f.source_doc, page=f.page,
        )

    return values


def build(db: Session, run_id: str, *, issuer: str = "",
          exposure: ExposurePosition | None = None,
          model_name: str = "", as_of: str | None = None) -> Appraisal:
    """Assemble the whole appraisal for one run, as of its decision date."""
    if as_of is None:
        as_of = db.execute(select(Run.decision_date).where(
            Run.run_id == run_id)).scalar_one_or_none()
    late: dict[str, str] = {}
    facts, withheld = collect_facts(db, run_id, as_of, late)
    metrics = compute_metrics(facts)
    _note_mixed_basis(facts, metrics)
    engine = PolicyEngine()
    values = policy_values(facts, metrics)
    values.update(_exposure_values(exposure))
    checks = engine.evaluate_all(values)

    name = issuer
    if not name:
        f = facts.get("issuer_name")
        name = (f.text or "") if f else ""

    return Appraisal(
        run_id=run_id, issuer=name, facts=facts, metrics=metrics, checks=checks,
        withheld=withheld, exposure=exposure,
        policy_version=engine.policy.version, policy_hash=engine.policy.hash,
        model_name=model_name, as_of=as_of, not_yet_public=late,
    )
