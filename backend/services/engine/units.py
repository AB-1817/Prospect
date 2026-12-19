"""Units, resolved once and recorded.

A net worth of 5,531.59 million, 553.16 crore and 55,315.9 lakh is one
number written three ways. A system that mixes them is wrong by a factor of
a hundred, silently. Every value is converted to a canonical unit on the way
in, and the conversion is kept so it can be shown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

#: Canonical units. Money is held in crore; everything else in its own terms.
INR_CRORE = "INR_CRORE"
INR = "INR"
SHARES = "SHARES"
PERCENT = "PERCENT"
TIMES = "TIMES"
COUNT = "COUNT"

#: How many of the canonical unit one of the source unit is worth.
_TO_CRORE: dict[str, Decimal] = {
    "INR_CRORE": Decimal(1),
    "INR_CR": Decimal(1),
    "CRORE": Decimal(1),
    "CR": Decimal(1),
    "INR_MILLION": Decimal("0.1"),      # 10 million = 1 crore
    "INR_MN": Decimal("0.1"),
    "MILLION": Decimal("0.1"),
    "MN": Decimal("0.1"),
    "INR_LAKH": Decimal("0.01"),        # 100 lakh = 1 crore
    "LAKH": Decimal("0.01"),
    "INR_THOUSAND": Decimal("0.0001"),
    "INR_BILLION": Decimal(100),
    "BILLION": Decimal(100),
    "BN": Decimal(100),
    "INR_ABSOLUTE": Decimal(1) / Decimal(10_000_000),
    "INR_UNITS": Decimal(1) / Decimal(10_000_000),
}

#: Units that mean "a rupee amount per share" and are never scaled.
_PER_SHARE = {"INR", "INR_PER_SHARE", "RS", "RUPEES"}
_DIMENSIONLESS = {"PERCENT", "PCT", "%", "TIMES", "X", "COUNT", "SHARES", "NUMBER"}


class UnitMismatch(ValueError):
    """Raised when a value cannot be placed on a known scale."""


@dataclass(frozen=True)
class Quantity:
    value: Decimal
    unit: str
    source_value: Decimal
    source_unit: str

    @property
    def converted(self) -> bool:
        return self.unit != self.source_unit

    def note(self) -> str:
        if not self.converted:
            return f"{self.source_value} {self.source_unit}"
        return f"{self.source_value} {self.source_unit} -> {self.value} {self.unit}"


def canonical_unit(unit: str | None) -> str:
    u = (unit or "").strip().upper().replace(" ", "_")
    if not u:
        return ""
    if u in _PER_SHARE:
        return INR
    if u in {"PCT", "%"}:
        return PERCENT
    if u in {"X"}:
        return TIMES
    if u in {"NUMBER"}:
        return COUNT
    if u in _TO_CRORE:
        return INR_CRORE
    if u in _DIMENSIONLESS:
        return u
    return u


def normalise(value: float | int | str | Decimal | None, unit: str | None) -> Quantity:
    """Place `value` on its canonical scale.

    Money becomes crore. Per-share amounts, percentages, multiples and share
    counts keep their own unit; scaling them would be the error, not the fix.
    """
    if value is None:
        raise UnitMismatch("no value to normalise")
    try:
        src = Decimal(str(value).replace(",", "").strip())
    except Exception as exc:  # noqa: BLE001
        raise UnitMismatch(f"{value!r} is not a number") from exc

    raw = (unit or "").strip().upper().replace(" ", "_")
    if not raw:
        raise UnitMismatch("no unit given; refusing to assume one")

    if raw in _PER_SHARE:
        return Quantity(src, INR, src, raw)
    if raw in _DIMENSIONLESS or raw in {"PCT", "%", "X", "NUMBER"}:
        return Quantity(src, canonical_unit(raw), src, raw)
    if raw in _TO_CRORE:
        return Quantity(src * _TO_CRORE[raw], INR_CRORE, src, raw)

    raise UnitMismatch(f"unknown unit {unit!r}")


_UNIT_WORDS = [
    (re.compile(r"\bin\s*(?:rs\.?|inr|₹)?\s*million\b|\b(?:rs\.?|inr|₹)\s*(?:in\s*)?million\b", re.I), "INR_MILLION"),
    (re.compile(r"\bin\s*(?:rs\.?|inr|₹)?\s*crore[s]?\b|\b(?:rs\.?|inr|₹)\s*(?:in\s*)?crore[s]?\b", re.I), "INR_CRORE"),
    (re.compile(r"\bin\s*(?:rs\.?|inr|₹)?\s*lakh[s]?\b", re.I), "INR_LAKH"),
    (re.compile(r"\bmillion\b", re.I), "INR_MILLION"),
    (re.compile(r"\bcrore[s]?\b", re.I), "INR_CRORE"),
    (re.compile(r"\blakh[s]?\b", re.I), "INR_LAKH"),
    (re.compile(r"%|\bper\s*cent\b|\bpercent\b", re.I), "PERCENT"),
    (re.compile(r"\btimes\b|\bx\b(?!\w)", re.I), "TIMES"),
]


def sniff_unit(text: str) -> str | None:
    """Unit implied by surrounding text, e.g. a table header '(in ₹ million)'.

    Used only to check a declared unit, never to invent one.
    """
    for pattern, unit in _UNIT_WORDS:
        if pattern.search(text or ""):
            return unit
    return None


def _scale(unit: str | None) -> Decimal | None:
    """Monetary scale of a unit, or None if it is not money."""
    return _TO_CRORE.get((unit or "").strip().upper().replace(" ", "_"))


def plausible(declared: str | None, context: str) -> tuple[bool, str]:
    """Does the declared unit contradict the page it was read from?

    The question this check can answer is narrow, and pretending otherwise
    made it reject correct readings. A page of a prospectus carries many
    units at once: a table header reading "in Rs million", a share count, a
    percentage, a price per share. Finding the word "million" somewhere on
    such a page is no evidence that a share count read from it was wrong.

    So the check is conclusive in one case only: the declared unit and the
    unit the page states are both monetary scales, and they differ. That is
    the million-for-crore error, wrong by a factor of ten, which is the
    mistake the whole unit apparatus exists to prevent. Everything else is
    inconclusive, and an inconclusive check is not a failure -- a gate that
    rejects what it cannot judge stops being a gate and becomes a wall.

    Returns (ok, why) and is never the only thing standing between a reading
    and an output: the quote and the number inside it come first.
    """
    raw = (declared or "").strip().upper().replace(" ", "_")
    if not raw:
        return False, "no unit declared"

    d_scale = _scale(raw)
    if d_scale is None:
        return True, (
            f"{raw} carries no scale, so the page's units cannot contradict it"
        )

    sniffed = sniff_unit(context)
    s_scale = _scale(sniffed) if sniffed else None
    if s_scale is None:
        return True, "page states no monetary scale; declared unit accepted"

    if d_scale == s_scale:
        return True, f"page says {sniffed}, matches"
    factor = (max(d_scale, s_scale) / min(d_scale, s_scale)).normalize()
    return False, (
        f"page says {sniffed} but the value is declared {raw} "
        f"- a factor of {factor:f}"
    )
