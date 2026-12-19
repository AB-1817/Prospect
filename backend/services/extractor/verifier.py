"""The verification gate.

A value arrives as a claim. Code then tries to break it: the sentence must
be on the page the model named, the number must be inside that sentence, and
the unit must agree with the page it came from. A claim that survives is
evidence. A claim that does not is an exception with the page attached -- it
never becomes a figure in a document.

Confidence plays no part. A value the model is sure of and cannot support is
treated exactly like a value with no citation at all.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation

from backend.services.engine.units import UnitMismatch, normalise, plausible
from backend.services.extractor import cellproof
from backend.services.extractor.contract import Extraction
from backend.services.extractor.field_catalogue import FieldSpec
from backend.services.parser.locator import Match, locate_quote, number_present
from backend.services.parser.pdf_parser import ParsedDocument


@dataclass
class Check:
    name: str
    passed: bool
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GateResult:
    passed: bool
    checks: list[Check] = field(default_factory=list)
    pdf_page: int | None = None
    printed_page: int | None = None
    bbox: dict | None = None
    matched_text: str = ""
    match_score: float = 0.0
    canonical_value: Decimal | None = None
    canonical_unit: str | None = None
    unit_note: str = ""
    #: A multi-period table row proves the figure is in the row, not which
    #: column it sits in. Such a field is verified but not unattended.
    ambiguous_row: bool = False
    candidate_numbers: list[str] = field(default_factory=list)
    advisories: list[str] = field(default_factory=list)
    #: Row, column, period and basis of the cell, as the page states them.
    cell: dict | None = None
    #: The model that read the field again and agreed, when one did.
    second_reader: str | None = None
    #: Set when the reported value was a phrase or a whole table row and the
    #: page proved exactly one figure inside it.
    narrowed_from: str | None = None

    @property
    def failed_check(self) -> str | None:
        return next((c.name for c in self.checks if not c.passed), None)

    @property
    def reason(self) -> str:
        bad = next((c for c in self.checks if not c.passed), None)
        return bad.detail if bad else "all checks passed"

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "checks": [c.to_dict() for c in self.checks],
            "pdf_page": self.pdf_page,
            "printed_page": self.printed_page,
            "bbox": self.bbox,
            "matched_text": self.matched_text[:400],
            "match_score": round(self.match_score, 2),
            "canonical_value": str(self.canonical_value) if self.canonical_value is not None else None,
            "canonical_unit": self.canonical_unit,
            "unit_note": self.unit_note,
            "failed_check": self.failed_check,
            "reason": self.reason,
            "ambiguous_row": self.ambiguous_row,
            "candidate_numbers": self.candidate_numbers,
            "advisories": self.advisories,
            "cell": self.cell,
            "second_reader": self.second_reader,
            "narrowed_from": self.narrowed_from,
        }


def verify(
    spec: FieldSpec,
    extraction: Extraction,
    doc: ParsedDocument,
    routed_pages: list[int],
    page_labels: dict[int, int],
    printed_to_pdf: dict[int, int],
) -> GateResult:
    """Check the claim, and if the value is a phrase, let the page narrow it.

    A reader asked for one figure sometimes answers with the line it read:
    "57,282,100 Equity Shares bearing face value of Rs. 2 each", or a whole
    table row. The figure is in there, correctly, but the claim as written
    cannot be checked against the page.

    Rather than refuse, each number inside the phrase is put through the
    entire gate on its own. One is accepted only when **exactly one**
    survives: the sentence on the page, the figure inside it, the row naming
    this line item and the column heading naming this period. Where two
    survive, the page has not settled which was meant and the field is
    refused as before. Nothing here relaxes a check; the page still decides,
    and the original wording is kept on the record.
    """
    first = _verify_once(spec, extraction, doc, routed_pages, page_labels,
                         printed_to_pdf)
    if first.passed or not spec.is_numeric or not extraction.found:
        return first

    candidates = _candidates(extraction.value)
    if len(candidates) < 2:
        return first

    candidates = [c for c in candidates
                  if not _denominated_wrongly(spec, c, extraction.quote)]
    survived = []
    for candidate in candidates:
        attempt = _verify_once(spec, extraction.model_copy(
            update={"value": candidate}), doc, routed_pages, page_labels,
            printed_to_pdf)
        if attempt.passed:
            survived.append((candidate, attempt))

    if len(survived) != 1:
        if len(survived) > 1:
            first.advisories.append(
                f"{len(survived)} of the figures in {extraction.value!r} fit "
                f"this field, so the page does not settle which was meant")
        return first

    value, result = survived[0]
    result.narrowed_from = extraction.value
    result.advisories.append(
        f"the reader answered with {extraction.value!r}; {value} is the only "
        f"figure in it that the page proves for this field")
    return result


#: Units that count things rather than measure money.
_COUNTS = {"SHARES", "COUNT"}

#: Units that are an amount of money.
_MONEY_UNITS = {"INR", "INR_MILLION", "INR_CRORE", "INR_LAKH"}

#: A rupee mark, in the forms a prospectus prints it.
_MONEY = r"(?:\u20b9|Rs\.?|INR)\s*"


def _denominated_wrongly(spec: FieldSpec, candidate: str, quote: str | None) -> bool:
    """Is this figure printed in units this field is not measured in?

    "57,282,100 Equity Shares bearing face value of Rs. 2 each" holds two
    figures, and both sit in a row that names the field. The page settles it
    anyway: it prints a rupee sign in front of one of them, and a share count
    is not written in rupees. The same works the other way round -- a figure
    printed with a per-cent sign after it is not an amount of money.
    """
    import re as _re

    unit = (spec.unit or "").upper()
    if not quote or unit not in _COUNTS | _MONEY_UNITS:
        return False
    plain = candidate.lstrip("-")
    grouped = _re.escape(plain)
    loose = r"[,\s]*".join(_re.escape(ch) for ch in plain)
    number = f"(?:{grouped}|{loose})"
    if unit in _COUNTS:
        return bool(_re.search(rf"{_MONEY}{number}\b", quote))
    # The mirror of the same rule: a figure the page prints with a per-cent
    # sign after it is a share of something, not an amount of money.
    return bool(_re.search(rf"{number}\s*%", quote))


def _candidates(value: str | None) -> list[str]:
    """The distinct figures written inside a reported value."""
    from backend.services.parser.locator import numbers_in

    seen, out = set(), []
    for number in numbers_in(value or ""):
        plain = number.lstrip("-")
        if plain in seen:
            continue
        seen.add(plain)
        out.append(number)
    return out


def _verify_once(
    spec: FieldSpec,
    extraction: Extraction,
    doc: ParsedDocument,
    routed_pages: list[int],
    page_labels: dict[int, int],
    printed_to_pdf: dict[int, int],
) -> GateResult:
    """Run every check in order. The first failure decides the outcome."""
    res = GateResult(passed=False)

    # 1. the model answered at all
    if not extraction.found:
        res.checks.append(Check("answered", False,
                                extraction.not_found_reason or "model reported no value"))
        return res
    res.checks.append(Check("answered", True, "model returned a value"))

    # 2. the answer has the parts the contract requires
    missing = [n for n, v in (("value", extraction.value), ("quote", extraction.quote),
                              ("page", extraction.page)) if not v]
    if missing:
        res.checks.append(Check("contract", False, f"reply omits {', '.join(missing)}"))
        return res
    res.checks.append(Check("contract", True, "value, quote and page all present"))

    # 3. the page cited is one we actually showed it
    pdf_page = _resolve_page(extraction.page, routed_pages, page_labels, printed_to_pdf)
    if pdf_page is None:
        res.checks.append(Check(
            "page_in_scope", False,
            f"cited page {extraction.page} is not among the pages supplied "
            f"({routed_pages[0]}..{routed_pages[-1]})"))
        return res
    res.pdf_page = pdf_page
    res.printed_page = page_labels.get(pdf_page, pdf_page)
    res.checks.append(Check("page_in_scope", True,
                            f"cited page maps to pdf page {pdf_page}"))

    # 4. the quoted sentence is on that page
    page = doc.page(pdf_page)
    match: Match = locate_quote(page, extraction.quote)
    res.match_score = match.score
    if not match.found:
        res.checks.append(Check(
            "quote_on_page", False,
            f"quoted text is not on page {res.printed_page} "
            f"(best score {match.score:.0f})"))
        return res
    res.bbox = match.bbox
    res.matched_text = match.matched_text
    res.checks.append(Check("quote_on_page", True,
                            f"found by {match.method} match, score {match.score:.0f}"))

    # 5. the number is inside the sentence meant to support it
    if spec.is_numeric:
        if not number_present(match.matched_text, _clean_number(extraction.value)):
            res.checks.append(Check(
                "number_in_quote", False,
                f"{extraction.value} does not appear in the quoted text"))
            return res
        res.checks.append(Check("number_in_quote", True,
                                f"{extraction.value} appears in the quoted text"))

        bad = _wrong_end_of_range(spec, match.matched_text, extraction.value)
        if bad:
            res.checks.append(Check("range_end", False, bad))
            return res

        # 6. the unit agrees with the page
        ok, why = plausible(extraction.unit, page.text)
        if not ok:
            res.checks.append(Check("unit_plausible", False, why))
            return res
        res.checks.append(Check("unit_plausible", True, why))

        # 7. the value converts onto a known scale
        try:
            q = normalise(_clean_number(extraction.value), extraction.unit)
        except UnitMismatch as exc:
            res.checks.append(Check("unit_known", False, str(exc)))
            return res
        res.canonical_value, res.canonical_unit = q.value, q.unit
        res.unit_note = q.note()
        res.checks.append(Check("unit_known", True, q.note()))

        # 8. the reader claims the period that was asked for
        if spec.period and extraction.period and \
                _period_key(extraction.period) != _period_key(spec.period):
            res.checks.append(Check(
                "period_matches", False,
                f"asked for {spec.period}, reply states {extraction.period}"))
            return res
        res.checks.append(Check("period_matches", True, extraction.period or "no period required"))

        # 9. the cell is the one asked for. A restated row carries one figure
        #    per period, so neither the right page nor the right row is
        #    evidence that the right year was read. The page's own headings
        #    have to say so, whatever the reader claimed.
        if spec.period:
            proof = cellproof.prove(page, spec, extraction.value, match)
            res.cell = proof.to_dict()
            if not proof.ok:
                res.ambiguous_row = proof.status == "unproven"
                res.candidate_numbers = _other_numbers(
                    match.matched_text, extraction.value)
                res.canonical_value = res.canonical_unit = None
                res.checks.append(Check(proof.failed or "cell_unproven", False,
                                        proof.reason))
                return res
            res.bbox = proof.cell_bbox or res.bbox
            res.checks.append(Check("cell_proven", True, proof.reason))
            ok, why = _unit_at_cell(extraction.unit, proof.unit)
            if not ok:
                res.canonical_value = res.canonical_unit = None
                res.checks.append(Check("cell_unit", False, why))
                return res
        elif spec.row_terms or spec.row_excludes:
            why = cellproof.misnamed(page, spec, _clean_number(extraction.value),
                                     match)
            if why:
                res.canonical_value = res.canonical_unit = None
                res.checks.append(Check("cell_row", False, why))
                return res
            res.checks.append(Check("cell_row", True,
                                    f"the page names it as {spec.label}"))

    else:
        # A text answer has to come from its quotation too. Word order may
        # differ ("15 October" for "October 15"); the words may not.
        absent = _words_not_in(extraction.value, match.matched_text, page.text)
        if absent:
            res.checks.append(Check(
                "text_in_quote", False,
                f"{', '.join(sorted(absent))} does not appear in the quoted text"))
            return res
        res.checks.append(Check("text_in_quote", True,
                                "every word of the value is in the quoted text"))

    res.passed = all(c.passed for c in res.checks)
    return res


def _words_not_in(value: str, quote: str, page: str) -> set[str]:
    """Words of the value the quotation lacks, and grades the page does not print.

    The matcher folds punctuation away, so BBB, BBB+ and BBB- look alike to
    it. A grade is therefore looked up on the page exactly as printed.
    """
    import re

    def words(text: str) -> set[str]:
        text = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", text.lower())
        return set(re.findall(r"[a-z]+|\d+", text))

    filler = {"and", "the", "of", "on", "a", "an", "is", "by", "to", "in"}
    grades = re.findall(r"(?<![A-Za-z])([A-D]{1,3}[+-]?)(?![A-Za-z0-9+-])", value)
    misprinted = {g for g in grades if not re.search(
        rf"(?<![A-Za-z]){re.escape(g)}(?![A-Za-z0-9+-])", page)}
    return (words(value) - words(quote) - filler) | misprinted


def _unit_at_cell(declared: str | None, stated: str | None) -> tuple[bool, str]:
    """The scale printed above the table must be the one declared."""
    from backend.services.engine.units import _scale

    a, b = _scale(declared), _scale(stated)
    if a is None or b is None or a == b:
        return True, "no contradiction"
    return False, (f"the table is stated in {stated} but the value is declared "
                   f"{declared}")


def _wrong_end_of_range(spec: FieldSpec, text: str, value: str | None) -> str | None:
    """A band prints both ends in one line; each field owns one of them."""
    import re

    if not spec.range_end:
        return None
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(?:to|-)\s*(?:rs\.?\s*|inr\s*)?"
                  r"(\d[\d,]*(?:\.\d+)?)", text, re.I)
    if not m:
        return None
    low, high = (Decimal(_clean_number(g)) for g in m.groups())
    want = low if spec.range_end == "low" else high
    if Decimal(_clean_number(value)) == want:
        return None
    return (f"{value} is the {'upper' if spec.range_end == 'low' else 'lower'} "
            f"end of the range; {spec.label} is {want}")


def _other_numbers(text: str, reported: str | None) -> list[str]:
    """Numbers in the quote other than the one reported."""
    from backend.services.parser.locator import numbers_in

    target = _clean_number(reported).rstrip("0").rstrip(".")
    out: list[str] = []
    for n in numbers_in(text):
        if n.rstrip("0").rstrip(".") == target:
            continue
        try:
            if abs(float(n)) < 1900 or abs(float(n)) > 2100:  # skip bare years
                out.append(n)
        except ValueError:
            continue
    seen, uniq = set(), []
    for n in out:
        if n not in seen:
            seen.add(n)
            uniq.append(n)
    return uniq


def _clean_number(value: str | None) -> str:
    """Digits and sign only. Brackets mean a loss in every statement here."""
    s = (value or "").replace(",", "").replace("\u20b9", "").strip()
    return f"-{s[1:-1].strip()}" if s.startswith("(") and s.endswith(")") else s


def _resolve_page(
    cited: int | None,
    routed: list[int],
    labels: dict[int, int],
    printed_to_pdf: dict[int, int],
) -> int | None:
    """Turn the page the model cited into a pdf index, if we showed it.

    The model is told to cite the printed number. A stray pdf index is a near
    miss rather than a fabrication, so it is accepted too -- but only when
    the number is not a printed page at all.

    The order matters more than it looks. In this prospectus the printed
    numbers trail the pdf indices by five, so printed 124 and pdf 124 are
    both real pages, nine apart. Falling back to the pdf reading whenever the
    printed page was not routed would quietly answer a correct citation with
    the wrong page, and then report the quote as missing from a page the
    reader never claimed. A routing miss should be reported as a routing
    miss.
    """
    if cited is None:
        return None
    allowed = set(routed)
    as_printed = printed_to_pdf.get(cited)
    if as_printed is not None:
        return as_printed if as_printed in allowed else None
    return cited if cited in allowed else None


def _period_key(period: str) -> str:
    return "".join(ch for ch in (period or "").upper() if ch.isalnum())


def second_pass_agrees(a, b, tolerance: Decimal = Decimal("0.0001")) -> tuple[bool, str]:
    """Do two independent reads of a critical field agree?

    Disagreement is an exception, never an average. Averaging two readings of
    a printed number invents a third that is on no page at all.
    """
    if a is None or b is None:
        return False, "one pass produced no value"
    try:
        x, y = Decimal(str(a)), Decimal(str(b))
    except (InvalidOperation, ValueError):
        same = str(a).strip() == str(b).strip()
        return same, "identical text" if same else f"{a!r} vs {b!r}"
    if x == y:
        return True, f"both passes read {x}"
    gap = abs(x - y) / (abs(x) if x else Decimal(1))
    if gap <= tolerance:
        return True, f"{x} and {y} agree within tolerance"
    return False, f"pass one read {x}, pass two read {y}"
