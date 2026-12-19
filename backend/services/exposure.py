"""Capital-market exposure limits.

AU Bank's exposure position arrives as a one-slide summary, and a one-slide
summary is not a ledger. It states percentages of net worth without stating
net worth, so the absolute headroom a reviewer actually needs is not in the
document at all.

This module reads what the slide says, derives only what can be derived, and
is explicit about the derivation's error bars. A percentage printed to two
decimal places carries a rounding interval; dividing by it yields an interval,
not a number. We report the interval. The alternative -- quoting a single
net-worth figure to the rupee from a rounded percentage -- would be a
fabrication dressed as arithmetic.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

#: "40% of net worth", "15% of Networth (19,626.95 crs)", "1.5% of Networth"
_PCT_OF_NET_WORTH = re.compile(
    r"([0-9]+(?:\.[0-9]+)?)\s*%\s*of\s*net\s*-?\s*worth", re.IGNORECASE
)
#: "Exposure as on September 30, 2026 902.71 Crore"
_EXPOSURE_LINE = re.compile(
    r"exposure\s+as\s+on\s+(?P<asof>[A-Za-z]+\s+\d{1,2},?\s+\d{4})\s+"
    r"(?P<amount>[0-9,]+(?:\.[0-9]+)?)\s*(?P<unit>crore|cr|crs)",
    re.IGNORECASE,
)
#: A parenthesised absolute base: "(19,626.95 crs)"
_BASE_IN_BRACKETS = re.compile(r"\(\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:crs?|crore)\s*\)",
                               re.IGNORECASE)


def _dec(text: str) -> Decimal:
    return Decimal(text.replace(",", "").strip())


@dataclass
class Limit:
    """One ceiling, as the slide states it."""

    kind: str                      # regulatory | internal
    label: str
    pct_of_net_worth: Decimal | None
    stated_as: str                 # the raw cell text, so a reviewer can check
    absolute_base: Decimal | None = None   # net worth, only if the slide states it

    @property
    def absolute(self) -> Decimal | None:
        if self.pct_of_net_worth is None or self.absolute_base is None:
            return None
        return self.absolute_base * self.pct_of_net_worth / Decimal(100)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind, "label": self.label,
            "pct_of_net_worth": str(self.pct_of_net_worth) if self.pct_of_net_worth is not None else None,
            "stated_as": self.stated_as,
            "absolute_base": str(self.absolute_base) if self.absolute_base is not None else None,
            "absolute": str(self.absolute) if self.absolute is not None else None,
        }


@dataclass
class ImpliedBase:
    """Net worth as implied by a rounded percentage: a range, not a figure."""

    low: Decimal
    high: Decimal
    from_amount: Decimal
    from_pct: Decimal

    @property
    def midpoint(self) -> Decimal:
        return (self.low + self.high) / Decimal(2)

    def note(self) -> str:
        return (
            f"net worth is not stated on the slide. {self.from_amount} Cr shown as "
            f"{self.from_pct}% of net worth implies between {self.low.quantize(Decimal('0.01'))} "
            f"and {self.high.quantize(Decimal('0.01'))} Cr, because {self.from_pct}% is itself "
            f"rounded. Any headroom computed from it inherits that width."
        )

    def to_dict(self) -> dict:
        return {"low": str(self.low), "high": str(self.high),
                "midpoint": str(self.midpoint), "note": self.note()}


@dataclass
class ExposurePosition:
    """What the exposure summary supports, and what it does not."""

    as_of: str | None = None
    utilised_cr: Decimal | None = None
    utilised_pct: Decimal | None = None
    limits: list[Limit] = field(default_factory=list)
    implied_net_worth: ImpliedBase | None = None
    advisories: list[str] = field(default_factory=list)
    source_document: str = ""

    def limit(self, kind: str) -> Limit | None:
        for l in self.limits:
            if l.kind == kind:
                return l
        return None

    def headroom_cr(self, kind: str = "internal") -> tuple[Decimal, Decimal] | None:
        """Headroom under a ceiling, as a range. None when it cannot be derived."""
        l = self.limit(kind)
        if l is None or l.pct_of_net_worth is None or self.utilised_cr is None:
            return None
        base = self.implied_net_worth
        if l.absolute_base is not None:
            ceiling = l.absolute
            return (ceiling - self.utilised_cr, ceiling - self.utilised_cr)
        if base is None:
            return None
        lo = base.low * l.pct_of_net_worth / Decimal(100) - self.utilised_cr
        hi = base.high * l.pct_of_net_worth / Decimal(100) - self.utilised_cr
        return (lo, hi)

    def to_dict(self) -> dict:
        return {
            "as_of": self.as_of,
            "utilised_cr": str(self.utilised_cr) if self.utilised_cr is not None else None,
            "utilised_pct": str(self.utilised_pct) if self.utilised_pct is not None else None,
            "limits": [l.to_dict() for l in self.limits],
            "implied_net_worth": self.implied_net_worth.to_dict() if self.implied_net_worth else None,
            "advisories": list(self.advisories),
            "source_document": self.source_document,
        }


def _imply_base(amount: Decimal, pct: Decimal) -> ImpliedBase:
    """Invert a rounded percentage into the interval of bases it could mean."""
    exponent = -pct.as_tuple().exponent
    half = Decimal(1).scaleb(-exponent) / Decimal(2)   # e.g. 4.41% -> 0.005
    lo_pct, hi_pct = pct + half, pct - half
    return ImpliedBase(
        low=amount * Decimal(100) / lo_pct,
        high=amount * Decimal(100) / hi_pct,
        from_amount=amount, from_pct=pct,
    )


def _slide_text(path: str | Path) -> tuple[list[list[str]], list[str]]:
    """Table rows and loose paragraphs, in reading order."""
    from pptx import Presentation

    rows: list[list[str]] = []
    lines: list[str] = []
    deck = Presentation(str(path))
    for slide in deck.slides:
        for shape in slide.shapes:
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    rows.append([c.text.replace(" ", " ").strip() for c in row.cells])
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    text = "".join(r.text for r in para.runs).replace(" ", " ").strip()
                    if text:
                        lines.append(text)
    return rows, lines


def read_exposure(path: str | Path) -> ExposurePosition:
    """Parse the exposure summary. Absent figures stay absent."""
    path = Path(path)
    pos = ExposurePosition(source_document=path.name)
    try:
        rows, lines = _slide_text(path)
    except Exception as exc:  # noqa: BLE001
        pos.advisories.append(f"the exposure summary could not be read: {exc}")
        return pos

    for line in lines:
        m = _EXPOSURE_LINE.search(line)
        if m:
            pos.as_of = m.group("asof").replace(",", "")
            pos.utilised_cr = _dec(m.group("amount"))
            break

    # The table carries the ceilings: regulatory, internal, utilisation.
    for row in rows:
        cells = [c for c in row if c]
        if len(cells) < 2 or not any("capital market" in c.lower() for c in cells):
            continue
        # Column order on the supplied slide: no, detail, regulatory, internal, status
        for cell in row:
            pct = _PCT_OF_NET_WORTH.search(cell)
            if not pct:
                continue
            value = _dec(pct.group(1))
            base = _BASE_IN_BRACKETS.search(cell)
            idx = row.index(cell)
            if "regulatory" in " ".join(rows[0]).lower() and idx == 2:
                kind, label = "regulatory", "Capital market exposure, regulatory ceiling"
            elif idx == 3:
                kind, label = "internal", "Capital market exposure, internal ceiling"
            else:
                kind, label = "utilisation", "Capital market exposure, utilisation"
            if kind == "utilisation":
                pos.utilised_pct = value
                continue
            pos.limits.append(Limit(kind, label, value, cell.strip(),
                                    _dec(base.group(1)) if base else None))

    if pos.utilised_cr is not None and pos.utilised_pct not in (None, Decimal(0)):
        pos.implied_net_worth = _imply_base(pos.utilised_cr, pos.utilised_pct)
        pos.advisories.append(pos.implied_net_worth.note())

    if pos.utilised_cr is None:
        pos.advisories.append(
            "no absolute exposure figure was found on the slide; group "
            "concentration cannot be tested in rupees")
    if not pos.limits:
        pos.advisories.append("no exposure ceiling was found on the slide")

    pos.advisories.append(
        "the slide is a position as at one date. It is not a ledger of "
        "individual scrip exposures, so single-issuer concentration cannot be "
        "read from it.")
    return pos
