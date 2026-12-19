"""Prose that cannot carry a number nobody can source.

The figures in this note have always been gate-verified. The narrative
sections were the hole: they shipped as drafting prompts, because a
paragraph of model prose cannot be checked the way a cell can, and shipping
it unchecked would have undone the rest.

A claim ledger closes that. Every sentence proposed for a narrative section
is recorded as a claim, with the evidence it rests on named by key. Then a
verifier reads the sentence back and asks one question of each figure in it:
is this number one of the values the claim cited? A figure that is not --
whether a model invented it, or a template formatted it wrongly -- blocks
the sentence. Blocked sentences do not reach the document; they reach the
exception report, with the number that could not be sourced.

Two consequences worth stating plainly:

A claim may be built here without a model at all. A sentence assembled from
verified facts by a template is as readable as a generated one and cannot
hallucinate, so the sections that are only a statement of facts are written
that way. The ledger does not care which wrote a claim; it checks both the
same.

The system still writes no recommendation, and nothing here judges the
issue. "Revenue fell 22.7% in FY2026" is a claim about a document. "The
company is struggling" is not a claim this system makes.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation

from backend.services.engine.appraisal import Appraisal

#: What a claim is made of, for the reader of the ledger.
FACTUAL = "factual"            # restates a verified fact
CALCULATED = "calculated"      # restates a computed metric
QUOTED = "quoted"              # repeats the engine's or the policy's own words
DRAFTED = "drafted"            # written by a model, checked the same way

SUPPORTED = "supported"
UNSUPPORTED = "unsupported"
BLOCKED_REASON = ("{value} appears in this sentence but is not among the "
                  "figures it cites ({cited})")

#: Numbers that are not claims about the issuer: years, section references,
#: and the small ordinals prose is made of.
_SAFE = re.compile(r"^(19|20)\d\d$")

_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


@dataclass
class Claim:
    """One sentence, and the evidence it is allowed to rest on."""

    id: str
    section: str
    text: str
    kind: str
    #: Fact keys and metric keys this sentence draws on.
    evidence: list[str] = field(default_factory=list)
    #: Text this sentence repeats verbatim: a policy check's own reason, or
    #: the sentence quoted from the page. A figure written inside it is
    #: sourced by it, in the way a figure copied out of a table is.
    quotes: list[str] = field(default_factory=list)
    status: str = SUPPORTED
    unsupported: list[str] = field(default_factory=list)
    #: Filled by the ledger: the citation behind each evidence key.
    sources: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == SUPPORTED

    def to_dict(self) -> dict:
        return asdict(self)


def _number(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


def _figures(text: str) -> list[str]:
    """Every figure written in a sentence, skipping years and ordinals."""
    out = []
    for raw in _NUMBER.findall(text):
        if _SAFE.match(raw.replace(",", "")):
            continue
        out.append(raw)
    return out


def _allowed(ap: Appraisal, keys: list[str]) -> list[Decimal]:
    """Every value the cited evidence can support, in any printed form."""
    values: list[Decimal] = []
    for key in keys:
        fact = ap.fact(key)
        if fact is not None and fact.value is not None:
            values.append(fact.value)
        metric = ap.metric(key)
        if metric is not None and metric.value is not None:
            values.append(metric.value)
    widened: list[Decimal] = []
    for value in values:
        widened.append(value)
        # The same figure is printed at different scales and roundings: a
        # crore figure quoted to two places, a percentage to one. Each is
        # the cited value, not a new one.
        for places in (0, 1, 2, 3):
            widened.append(round(value, places))
        widened.append(value * 100)          # a share written as a percentage
        widened.append(value / 100)
    return widened


def _written_in(ap: Appraisal, claim: Claim) -> str:
    """Every piece of source text this claim is allowed to repeat."""
    parts = list(claim.quotes)
    for key in claim.evidence:
        fact = ap.fact(key)
        if fact is not None:
            parts += [fact.text or "", fact.quote or ""]
    return " ".join(parts)


def check(ap: Appraisal, claim: Claim) -> Claim:
    """Block the sentence if it states a figure its evidence cannot."""
    allowed = _allowed(ap, claim.evidence)
    source_text = _written_in(ap, claim)
    unsupported = []
    for written in _figures(claim.text):
        value = _number(written)
        if value is None:
            continue
        # A figure printed inside the evidence itself -- "100% Book Built
        # Offer" in the fact's own text, or a threshold inside the policy
        # check being quoted -- is sourced by that evidence.
        if written in source_text or written.replace(",", "") in source_text:
            continue
        if not any(abs(value - ok) <= Decimal("0.005") for ok in allowed):
            unsupported.append(written)
    claim.unsupported = unsupported
    claim.status = UNSUPPORTED if unsupported else SUPPORTED
    claim.sources = [c for c in (_citation(ap, k) for k in claim.evidence) if c]
    return claim


def _citation(ap: Appraisal, key: str) -> dict | None:
    fact = ap.fact(key)
    if fact is not None:
        return {"key": key, "label": fact.label, "document": fact.source_doc,
                "page": fact.page, "quote": (fact.quote or "")[:200],
                "origin": fact.origin}
    metric = ap.metric(key)
    if metric is not None:
        return {"key": key, "label": metric.label, "document": "",
                "page": None, "quote": metric.formula, "origin": "calculated"}
    return None


def reason(claim: Claim) -> str:
    return BLOCKED_REASON.format(value=", ".join(claim.unsupported),
                                 cited=", ".join(claim.evidence) or "nothing")


# ------------------------------------------------------------- the ledger

@dataclass
class Ledger:
    claims: list[Claim] = field(default_factory=list)

    def add(self, claim: Claim) -> Claim:
        self.claims.append(claim)
        return claim

    def section(self, name: str) -> list[Claim]:
        return [c for c in self.claims if c.section == name and c.ok]

    @property
    def blocked(self) -> list[Claim]:
        return [c for c in self.claims if not c.ok]

    def to_dict(self) -> dict:
        return {"claims": [c.to_dict() for c in self.claims],
                "supported": sum(1 for c in self.claims if c.ok),
                "blocked": len(self.blocked)}


def _say(ap: Appraisal, key: str, pattern: str, *, unit: str = "") -> str | None:
    """A sentence about one fact, or None when the fact is not verified."""
    fact = ap.fact(key)
    if fact is None:
        return None
    if fact.value is not None:
        shown = f"{fact.value:,.2f}".rstrip("0").rstrip(".")
        return pattern.format(value=f"{shown}{unit}")
    return pattern.format(value=fact.text) if fact.text else None


def build(ap: Appraisal, drafted: dict[str, str] | None = None) -> Ledger:
    """The claims this case supports, section by section.

    Each is a statement of what a document says or what the engine computed,
    written from the verified record rather than generated. Anything a model
    wrote is added alongside and checked by the same rule.
    """
    ledger = Ledger()
    n = 0

    def claim(section: str, text: str | None, evidence: list[str],
              kind: str = FACTUAL, quotes: list[str] | None = None) -> None:
        nonlocal n
        if not text:
            return
        n += 1
        ledger.add(check(ap, Claim(id=f"C{n:03d}", section=section, text=text,
                                   kind=kind, evidence=list(evidence),
                                   quotes=list(quotes or []))))

    # -- what the offer is -------------------------------------------
    issuer = ap.fact("issuer_name")
    if issuer is not None:
        claim("business_overview",
              f"The issuer is {issuer.text}, as named on the cover of the "
              f"offer document.", ["issuer_name"])
    claim("business_overview",
          _say(ap, "issue_type", "The offer is a {value}."), ["issue_type"])

    size = ap.metric("issue_size")
    shares = ap.fact("offer_for_sale_shares")
    if size is not None and size.ok and shares is not None:
        claim("business_overview",
              f"The offer comprises {shares.value:,.0f} equity shares, which at "
              f"the cap price is {size.display()}.",
              ["offer_for_sale_shares", "issue_size", "price_band_upper"],
              CALCULATED)

    # -- where the money goes ----------------------------------------
    claim("objects_of_the_offer",
          _say(ap, "objects_of_offer", "{value}"), ["objects_of_offer"])
    fresh = ap.value("fresh_issue_shares")
    if fresh is not None and fresh == 0:
        claim("objects_of_the_offer",
              "There is no fresh issue, so the company receives no part of the "
              "proceeds; the shares on offer are sold by existing holders.",
              ["fresh_issue_shares", "offer_for_sale_shares"])

    # -- the numbers, as the engine computed them --------------------
    for key, pattern in (
        ("pat_margin_fy26", "Profit after tax was {value} of revenue in FY2026."),
        ("revenue_growth_fy26", "Revenue moved {value} between FY2025 and FY2026."),
        ("pat_growth_fy26", "Profit after tax moved {value} over the same year."),
        ("pe_upper", "At the cap price the offer is priced at {value} earnings."),
        ("return_on_net_worth", "Return on net worth was {value} in FY2026."),
    ):
        metric = ap.metric(key)
        if metric is not None and metric.ok:
            claim("financial_performance", pattern.format(value=metric.display()),
                  [key, *[i.key for i in metric.inputs]], CALCULATED)

    # -- what the committee still has to settle ----------------------
    for key, why in sorted(ap.withheld.items()):
        claim("open_questions", f"{key} is withheld from this note: {why}",
              [], QUOTED, quotes=[why])
    for check_ in ap.checks:
        if check_.status in ("fail", "manual_review", "blocked"):
            claim("open_questions", f"{check_.name}: {check_.reason}",
                  [], QUOTED, quotes=[check_.name, check_.reason])

    # -- anything a model wrote, held to the same rule ---------------
    for section, text in (drafted or {}).items():
        for sentence in _sentences(text):
            claim(section, sentence, _mentioned(ap, sentence), DRAFTED)

    return ledger


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def _mentioned(ap: Appraisal, sentence: str) -> list[str]:
    """The verified facts a drafted sentence appears to rest on.

    A model is not asked to name its evidence, so the ledger looks for the
    figures it used. A sentence whose figures match nothing verified cites
    nothing, and is blocked -- which is the intended outcome.
    """
    written = {_number(f) for f in _figures(sentence)}
    written.discard(None)
    keys = []
    for key, fact in ap.facts.items():
        if fact.value is not None and any(
                abs(fact.value - w) <= Decimal("0.005") or
                abs(fact.value * 100 - w) <= Decimal("0.005")
                for w in written):
            keys.append(key)
    for key, metric in ap.metrics.items():
        if metric.value is not None and any(
                abs(metric.value - w) <= Decimal("0.005") for w in written):
            keys.append(key)
    return keys
