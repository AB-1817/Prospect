"""Do two figures contradict each other, or do they measure different things?

Two numbers may differ because one source is wrong. They may also differ
because one is gross and the other net, one is consolidated and the other
standalone, or one is printed to fewer decimals. Only the first is a
contradiction. This module names the reason whenever the case's own verified
facts can prove it, and otherwise leaves the difference standing.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import ROUND_HALF_UP, Decimal

CRORE = Decimal(10_000_000)

SAME = "same"
ROUNDING = "printed_precision"
PERIOD = "different_period"
BASIS = "different_basis"
DEFINITION = "different_definition"
CONTRADICTION = "contradiction"


@dataclass
class Verdict:
    kind: str
    detail: str

    @property
    def conflicts(self) -> bool:
        return self.kind == CONTRADICTION

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Definition:
    """One legitimate way of stating a measure, computed from verified facts."""

    key: str
    label: str
    value: Decimal
    unit: str
    formula: str
    inputs: list[str]

    def to_dict(self) -> dict:
        return {**asdict(self), "value": format(self.value, "f")}


def places(value: Decimal) -> int:
    return max(0, -value.as_tuple().exponent)


def agrees_as_printed(a: Decimal, b: Decimal) -> bool:
    """Equal once the longer figure is rounded to the shorter one's decimals."""
    coarse, fine = (a, b) if places(a) <= places(b) else (b, a)
    step = Decimal(1).scaleb(-places(coarse))
    return fine.quantize(step, rounding=ROUND_HALF_UP) == coarse


def compare(a: Decimal, b: Decimal, *, period_a=None, period_b=None,
            basis_a=None, basis_b=None,
            definitions: list[Definition] | None = None) -> Verdict:
    if period_a and period_b and period_a != period_b:
        return Verdict(PERIOD, f"one is for {period_a}, the other for {period_b}")
    if a == b:
        return Verdict(SAME, "the figures are equal")
    if basis_a and basis_b and basis_a != basis_b:
        return Verdict(BASIS, f"one is {basis_a}, the other {basis_b}")
    if places(a) != places(b) and min(places(a), places(b)) >= 1 \
            and agrees_as_printed(a, b):
        return Verdict(ROUNDING, f"{a} and {b} agree to the decimals printed")
    hit_a = [d for d in definitions or [] if agrees_as_printed(a, d.value)]
    hit_b = [d for d in definitions or [] if agrees_as_printed(b, d.value)]
    if hit_a and hit_b and hit_a[0].key != hit_b[0].key:
        return Verdict(DEFINITION, (
            f"{a} is the {hit_a[0].label} ({hit_a[0].formula}); {b} is the "
            f"{hit_b[0].label} ({hit_b[0].formula})"))
    return Verdict(CONTRADICTION, f"{a} and {b} differ, and no definition "
                                  f"supported by the verified facts explains it")


def issue_size_definitions(facts: dict) -> list[Definition]:
    """The ways an offer's size is commonly quoted, each from cited inputs."""
    def v(key):
        f = facts.get(key)
        return f.value if f is not None else None

    ofs, high = v("offer_for_sale_shares"), v("price_band_upper")
    low = v("price_band_lower")
    fresh = v("fresh_issue_shares")
    if fresh is None and v("pre_issue_shares") is not None \
            and v("pre_issue_shares") == v("post_issue_shares"):
        fresh = Decimal(0)
    reserved, discount = v("employee_reservation_shares"), v("employee_discount")
    if ofs is None or fresh is None:
        return []
    shares = ofs + fresh
    out = []
    if high is not None:
        out.append(Definition(
            "gross_at_cap", "gross offer amount at the cap price",
            shares * high / CRORE, "INR_CRORE", "offer shares x cap price",
            ["offer_for_sale_shares", "price_band_upper"]))
        if reserved is not None and discount is not None:
            out.append(Definition(
                "net_of_employee_discount",
                "offer amount at the cap price after the employee discount",
                (shares * high - reserved * discount) / CRORE, "INR_CRORE",
                "offer shares x cap price - reserved shares x discount",
                ["offer_for_sale_shares", "price_band_upper",
                 "employee_reservation_shares", "employee_discount"]))
        if reserved is not None:
            out.append(Definition(
                "net_offer",
                "net offer at the cap price, without the employee portion",
                (shares - reserved) * high / CRORE, "INR_CRORE",
                "(offer shares - reserved shares) x cap price",
                ["offer_for_sale_shares", "employee_reservation_shares",
                 "price_band_upper"]))
    if low is not None:
        out.append(Definition(
            "gross_at_floor", "gross offer amount at the floor price",
            shares * low / CRORE, "INR_CRORE", "offer shares x floor price",
            ["offer_for_sale_shares", "price_band_lower"]))
    return out


def definitions_for(field_key: str, facts: dict) -> list[Definition]:
    return issue_size_definitions(facts) if field_key.startswith("issue_size") else []


def explain(value: Decimal, definitions: list[Definition]) -> dict:
    """Which definition, if any, does a figure quoted elsewhere match?"""
    if not definitions:
        return {"kind": "cannot_tell", "matches": [], "definitions": [],
                "detail": "the facts this measure rests on are not verified yet"}
    matches = [d for d in definitions if agrees_as_printed(value, d.value)]
    primary = definitions[0]
    listed = [d.to_dict() for d in definitions]
    if not matches:
        near = min(definitions, key=lambda d: abs(d.value - value))
        return {"kind": CONTRADICTION, "matches": [], "definitions": listed,
                "detail": (f"{value} matches no supported definition. The nearest "
                           f"is the {near.label}, {near.value:f}, a gap of "
                           f"{abs(near.value - value):f}")}
    hit = matches[0]
    detail = f"{value} is the {hit.label} ({hit.formula})"
    if hit is not primary:
        detail += (f". It differs from the {primary.label} by "
                   f"{primary.value - hit.value:f}, which the verified facts "
                   f"account for in full")
    return {"kind": SAME if hit is primary else DEFINITION, "detail": detail,
            "matches": [d.to_dict() for d in matches], "definitions": listed}
