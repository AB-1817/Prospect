"""Hand annotations, put through the same gate as the model's readings.

Two things are wanted from one file.

The first is a benchmark. Accuracy is a claim about agreement with a human
who read the document, so the team reads every mandatory field by hand and
records what the page says, with the page and the sentence. Scoring is then
a comparison, not an opinion.

The second is a system that can be demonstrated without a model behind it.
The annotations are fed in as readings and are subject to every check a
model's answer faces: the sentence must be on the cited page, the number
must be inside the sentence, the unit must agree. A hand annotation gets no
privilege for being human. An annotation that cannot be supported by the
page is rejected exactly as a model's would be, and the rejection is a
finding about the annotation, not about the system.

What the two uses share is the reason they are honest: neither lets anyone
assert a figure without the document agreeing.
"""

from __future__ import annotations

import re
import hashlib
from dataclasses import dataclass, field as dc_field
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path

import yaml

from backend.config import BASE_DIR
from backend.services.extractor.contract import Extraction
from backend.services.extractor.gemini import LlmReply

GOLD_PATH = BASE_DIR / "backend" / "data" / "gold_set.yaml"

#: Stamped on every reading that came from the annotations rather than a model.
ANNOTATOR = "hand-annotation"


@dataclass(frozen=True)
class GoldEntry:
    """One field as a person read it, or a reasoned statement of absence."""

    key: str
    annotator: str
    #: Part of the file name of the document this was read from, matched
    #: case-blind. An annotation is a reading of one document, not of a kind
    #: of document: two exchange filings may both be in the package and only
    #: one of them carries the sentence quoted here.
    document: str = ""
    page: int | None = None
    value: str | None = None
    unit: str | None = None
    period: str | None = None
    quote: str | None = None
    note: str = ""
    #: True when this is a second reading of a field already annotated from
    #: its authoritative source.
    #:
    #: The price band is stated by the exchange filing and again by the price
    #: band advertisements. A witness entry lets the annotations answer for
    #: the second document too, so that corroboration can be demonstrated
    #: with the model switched off. It is deliberately not scored: accuracy
    #: is agreement per field, and counting one field twice because two
    #: documents happen to state it would inflate the denominator with the
    #: easiest readings in the package.
    corroborates: bool = False
    #: True when the document genuinely does not state the field. `note` then
    #: has to say why, and the field is reported as a gap, not a failure.
    absent: bool = False

    @property
    def asserted(self) -> bool:
        return not self.absent

    def as_extraction(self) -> Extraction:
        """The annotation in the shape a reading takes.

        Confidence is zero and stays zero. The gate does not read it, and an
        annotation is not evidence of its own correctness -- the page is.
        """
        if self.absent:
            return Extraction(found=False, confidence=0.0,
                              not_found_reason=self.note or "not stated in the source")
        return Extraction(
            found=True, value=self.value, unit=self.unit, period=self.period,
            page=self.page, quote=self.quote, confidence=0.0,
        )

    def numeric(self) -> Decimal | None:
        if self.value is None:
            return None
        try:
            return Decimal(str(self.value).replace(",", "").replace("₹", "").strip())
        except InvalidOperation:
            return None


@dataclass
class GoldSet:
    version: str
    annotated_on: str
    entries: dict[str, GoldEntry] = dc_field(default_factory=dict)
    #: Second readings of fields already in `entries`, from other documents.
    #: Kept apart so that scoring iterates the scored set and nothing else.
    witnesses: list[GoldEntry] = dc_field(default_factory=list)
    digest: str = ""
    note: str = ""

    def get(self, key: str) -> GoldEntry | None:
        """The authoritative annotation of a field."""
        return self.entries.get(key)

    def witnesses_for(self, key: str) -> list[GoldEntry]:
        return [w for w in self.witnesses if w.key == key]

    def for_document(self, key: str, document: str) -> GoldEntry | None:
        """The annotation of this field made from this document, if any.

        Asked without a document name, the authoritative entry answers. Asked
        with one, only an annotation actually read from that document does --
        a witness is not a general-purpose stand-in, it is a reading of one
        named file.
        """
        primary = self.entries.get(key)
        if not document:
            return primary
        for candidate in ([primary] if primary else []) + self.witnesses_for(key):
            if candidate.document and candidate.document.lower() in document.lower():
                return candidate
        return None

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries.values())

    @property
    def asserted(self) -> list[GoldEntry]:
        return [e for e in self.entries.values() if e.asserted]

    @property
    def absent(self) -> list[GoldEntry]:
        return [e for e in self.entries.values() if e.absent]

    def summary(self) -> dict:
        return {
            "version": self.version, "annotated_on": self.annotated_on,
            "digest": self.digest, "fields": len(self.entries),
            "asserted": len(self.asserted), "recorded_absent": len(self.absent),
            "witnesses": len(self.witnesses),
        }


@lru_cache(maxsize=1)
def load_gold_set(path: str | Path = GOLD_PATH) -> GoldSet:
    raw_bytes = Path(path).read_bytes()
    raw = yaml.safe_load(raw_bytes.decode("utf-8"))
    entries: dict[str, GoldEntry] = {}
    witnesses: list[GoldEntry] = []
    for item in raw.get("entries") or []:
        e = GoldEntry(
            key=item["key"],
            annotator=item.get("annotator", ANNOTATOR),
            document=(item.get("document") or "").strip(),
            page=item.get("page"),
            value=None if item.get("value") is None else str(item["value"]),
            unit=item.get("unit"),
            period=item.get("period"),
            quote=item.get("quote"),
            note=(item.get("note") or "").strip(),
            absent=bool(item.get("absent")),
            corroborates=bool(item.get("corroborates")),
        )
        if e.absent and not e.note:
            raise ValueError(f"{e.key} is recorded absent without saying why")
        if e.asserted and not (e.value and e.quote and e.page):
            raise ValueError(f"{e.key} asserts a value without a page and a quote")
        if not e.corroborates:
            if e.key in entries:
                raise ValueError(
                    f"gold set names {e.key} twice. A second reading of one "
                    f"field from another document is a witness: mark it "
                    f"`corroborates: true`, so that it answers for that "
                    f"document without being scored as a second field")
            entries[e.key] = e
            continue
        if not e.document:
            raise ValueError(
                f"{e.key} corroborates but does not name the document it was "
                f"read from, so nothing could be corroborated")
        if e.absent:
            raise ValueError(
                f"{e.key} corroborates and is also recorded absent. A witness "
                f"that states nothing is not a witness")
        witnesses.append(e)

    for w in witnesses:
        primary = entries.get(w.key)
        if primary is None:
            raise ValueError(
                f"{w.key} corroborates a field that is not annotated from its "
                f"own source. Annotate the authoritative reading first")
        if primary.document and (
                primary.document.lower() == w.document.lower()):
            raise ValueError(
                f"{w.key} is annotated twice from {w.document!r}. Reading one "
                f"document twice is not two sources agreeing")

    return GoldSet(
        version=raw["version"],
        annotated_on=raw.get("annotated_on", ""),
        entries=entries,
        witnesses=witnesses,
        note=(raw.get("note") or "").strip(),
        digest=hashlib.sha256(raw_bytes).hexdigest()[:16],
    )


class AnnotationSource:
    """Stands where the model stands, and answers from the annotations.

    It satisfies the interface the pipeline calls, so routing, the gate and
    storage all run unchanged, and a hand annotation reaches an output only
    by surviving the same checks.
    """

    #: A file on this machine. Nothing is sent anywhere.
    remote = False
    #: A fixed source read twice returns the same answer. Asking it twice
    #: would turn one reading into two that agree, which is a fiction.
    supports_second_pass = False

    def __init__(self, gold: GoldSet | None = None, model: str = ANNOTATOR):
        self.gold = gold or load_gold_set()
        self.model = model
        self.asked: list[str] = []

    def for_field(self, key: str, document: str = "") -> Extraction:
        if self.gold.get(key) is None:
            return Extraction(
                found=False, confidence=0.0,
                not_found_reason=(
                    "no hand annotation exists for this field, so there is "
                    "nothing to read it from with the model switched off"
                ),
            )
        entry = self.gold.for_document(key, document)
        if entry is None:
            annotated = self.gold.get(key).document
            others = [w.document for w in self.gold.witnesses_for(key)]
            read_from = ", ".join(repr(d) for d in [annotated] + others if d)
            return Extraction(
                found=False, confidence=0.0,
                not_found_reason=(
                    f"this field was annotated from {read_from}, not from "
                    f"{document!r}. An annotation is a reading of one named "
                    f"document and is not offered as a reading of another"
                ),
            )
        return entry.as_extraction()

    def extract(self, prompt: str, temperature: float = 0.0,
                attempts: int = 4, key: str | None = None,
                document: str = "") -> LlmReply:
        """Answer for one field. `prompt` is accepted and ignored.

        A person annotating has the whole document in front of them, so the
        routed pages are not what limits the answer. The gate still is: the
        cited page must be one the pipeline routed, so an annotation that is
        true but sits outside the routed window is rejected -- which is a
        finding about the routing, and is meant to be.
        """
        self.asked.append(key or "?")
        extraction = self.for_field(key, document) if key else Extraction(
            found=False, confidence=0.0,
            not_found_reason="the reader was not told which field to annotate",
        )
        return LlmReply(extraction, cached=True, model=self.model,
                        raw=extraction.model_dump())


# ----------------------------------------------------------------- scoring


#: How one field's reading compares with the annotation of it.
AGREE = "agree"
DISAGREE = "disagree"
MISSED = "missed"              # annotated, but the system has no reading
INVENTED = "invented"          # read, but annotated as not stated
ABSENT_BOTH = "absent_both"    # both say the document does not state it
UNANNOTATED = "unannotated"    # no annotation to compare against


@dataclass
class Comparison:
    key: str
    outcome: str
    expected: str | None = None
    found: str | None = None
    detail: str = ""

    def to_dict(self) -> dict:
        return {"field": self.key, "outcome": self.outcome,
                "expected": self.expected, "found": self.found,
                "detail": self.detail}


@dataclass
class Scorecard:
    run_id: str
    gold_digest: str
    comparisons: list[Comparison] = dc_field(default_factory=list)

    def of(self, outcome: str) -> list[Comparison]:
        return [c for c in self.comparisons if c.outcome == outcome]

    @property
    def judged(self) -> int:
        """Fields the annotations can speak to at all."""
        return len([c for c in self.comparisons if c.outcome != UNANNOTATED])

    @property
    def accuracy(self) -> Decimal | None:
        """Agreement with the annotations, over the fields they cover.

        Absences count. A field the document does not state, and which the
        system also leaves unstated, is a correct answer -- treating it as
        uncovered would reward a system that guesses at everything.
        """
        judged = self.judged
        if not judged:
            return None
        right = len(self.of(AGREE)) + len(self.of(ABSENT_BOTH))
        return (Decimal(right) / Decimal(judged) * 100).quantize(Decimal("0.01"))

    def summary(self) -> dict:
        return {
            "run_id": self.run_id,
            "gold_digest": self.gold_digest,
            "fields_compared": len(self.comparisons),
            "fields_judged": self.judged,
            "agree": len(self.of(AGREE)),
            "absent_in_both": len(self.of(ABSENT_BOTH)),
            "disagree": len(self.of(DISAGREE)),
            "missed": len(self.of(MISSED)),
            "invented": len(self.of(INVENTED)),
            "unannotated": len(self.of(UNANNOTATED)),
            "accuracy_pct": None if self.accuracy is None else str(self.accuracy),
        }


def _same(a: Decimal | None, b: Decimal | None, text_a: str, text_b: str) -> bool:
    """Do two readings of one field state the same thing?

    Numbers are compared as numbers, so 36,48,013 and 3648013 agree. Text is
    compared case-blind after collapsing whitespace, and one being contained
    in the other counts: a reading of "Crisil BBB+/Stable" and an annotation
    of "Crisil BBB+/Stable (Assigned)" are the same grade, and an argument
    about the parenthesis is not an accuracy finding.
    """
    if a is not None and b is not None:
        return a == b
    x = _plain(text_a)
    y = _plain(text_b)
    if not x or not y:
        return False
    return x == y or x in y or y in x


#: A defined-term gloss: the ("BSE") in "BSE Limited ("BSE")". A prospectus
#: inserts these the first time it names anything, and they are the document
#: introducing an abbreviation, not a different fact. Left in, they defeat the
#: containment rule from both directions at once, which is how a correct
#: reading of the listing exchanges was being scored as a wrong one.
_GLOSS = re.compile(r'\(\s*[\u201c\u201d"\u2018\u2019\']*[A-Za-z&./ ]{1,24}'
                    r'[\u201c\u201d"\u2018\u2019\']*\s*\)')


def _plain(text: str) -> str:
    out = _GLOSS.sub(" ", text or "")
    out = re.sub(r'[\u201c\u201d\u2018\u2019"\']', "", out)
    return " ".join(out.split()).lower()


def score(db, run_id: str, gold: GoldSet | None = None) -> Scorecard:
    """Compare a run's verified readings against the annotations.

    Only verified readings count as readings. A value the gate rejected never
    reached an output, so scoring it as a wrong answer would punish the system
    for the thing it got right.
    """
    from backend.models import ExtractedField, VerificationStatus

    gold = gold or load_gold_set()
    card = Scorecard(run_id=run_id, gold_digest=gold.digest)

    rows = (db.query(ExtractedField)
              .filter(ExtractedField.run_id == run_id)
              .all())
    verified = {r.field_key: r for r in rows
                if r.status == VerificationStatus.VERIFIED}

    for entry in gold:
        row = verified.get(entry.key)
        if entry.absent:
            if row is None:
                card.comparisons.append(Comparison(
                    entry.key, ABSENT_BOTH,
                    detail="both the annotation and the run leave this unstated"))
            else:
                card.comparisons.append(Comparison(
                    entry.key, INVENTED, expected=None, found=row.raw_value,
                    detail=(f"the run reports {row.raw_value!r} from page "
                            f"{row.page}, but the annotation records the "
                            f"document as not stating it: {entry.note}")))
            continue
        if row is None:
            card.comparisons.append(Comparison(
                entry.key, MISSED, expected=entry.value,
                detail=f"annotated from page {entry.page}, no verified reading"))
            continue
        got = None
        if row.canonical_text is not None:
            try:
                got = Decimal(row.canonical_text)
            except InvalidOperation:
                got = None
        want = entry.numeric()
        if want is not None and got is not None:
            # the annotation is in the unit it was printed in; the reading is
            # canonical, so compare on the canonical scale
            from backend.services.engine.units import UnitMismatch, normalise
            try:
                want = normalise(want, entry.unit).value
            except UnitMismatch:
                pass
        if _same(want, got, entry.value or "", row.raw_value or ""):
            card.comparisons.append(Comparison(
                entry.key, AGREE, expected=entry.value, found=row.raw_value))
        else:
            card.comparisons.append(Comparison(
                entry.key, DISAGREE, expected=entry.value, found=row.raw_value,
                detail=(f"annotated {entry.value!r} from page {entry.page}, "
                        f"read {row.raw_value!r} from page {row.page}")))

    for key in sorted(set(verified) - set(gold.entries)):
        card.comparisons.append(Comparison(
            key, UNANNOTATED, found=verified[key].raw_value,
            detail="no annotation covers this field, so it is not scored"))
    return card
