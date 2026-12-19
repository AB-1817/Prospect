"""The calculation engine.

Arithmetic happens here, in Decimal, on unrounded inputs, and never inside a
language model. Every result carries the formula that produced it and the
fields it consumed, so any number in a finished document can be walked back
to the pages it rests on.

Guards refuse rather than guess. A ratio on a loss-making stub period, a
division by zero, a growth rate across non-comparable periods: each returns
a blocked metric with a reason, not a plausible-looking figure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, DivisionByZero, InvalidOperation, localcontext

from backend.services.engine.units import INR, INR_CRORE, PERCENT, SHARES, TIMES

#: Working precision. Display rounding happens at the very end, never here.
PRECISION = 28


class Blocked(Exception):
    """A guard refused to produce a number."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Input:
    key: str
    value: Decimal
    unit: str
    source: str = ""
    page: int | None = None
    period: str | None = None

    def to_dict(self) -> dict:
        return {"key": self.key, "value": str(self.value), "unit": self.unit,
                "source": self.source, "page": self.page, "period": self.period}


@dataclass
class MetricResult:
    key: str
    label: str
    value: Decimal | None
    unit: str
    formula: str
    inputs: list[Input] = field(default_factory=list)
    period: str | None = None
    blocked_reason: str | None = None
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.value is not None and self.blocked_reason is None

    def display(self, places: int = 2) -> str:
        """Rounded for reading only. The stored value stays unrounded."""
        if self.value is None:
            return "-"
        q = Decimal(1).scaleb(-places)
        v = self.value.quantize(q)
        if self.unit == PERCENT:
            return f"{v}%"
        if self.unit == TIMES:
            return f"{v}x"
        if self.unit == INR_CRORE:
            return f"Rs {v:,} Cr"
        if self.unit == INR:
            return f"Rs {v:,}"
        if self.unit in (SHARES, "COUNT"):
            return f"{self.value.quantize(Decimal(1)):,}"
        return str(v)

    def to_dict(self) -> dict:
        return {
            "key": self.key, "label": self.label,
            "value": str(self.value) if self.value is not None else None,
            "display": self.display(), "unit": self.unit, "period": self.period,
            "formula": self.formula, "inputs": [i.to_dict() for i in self.inputs],
            "status": "computed" if self.ok else "blocked",
            "blocked_reason": self.blocked_reason, "note": self.note,
        }


# --------------------------------------------------------------------- guards

def guard_denominator(name: str, value: Decimal) -> None:
    if value == 0:
        raise Blocked(f"{name} is zero; the ratio has no value")
    if value < 0:
        raise Blocked(
            f"{name} is negative ({value}); a multiple on a negative "
            f"denominator reads as a discount and would mislead"
        )


def guard_comparable(a_period: str | None, b_period: str | None) -> None:
    """Refuse to compare a stub period with a full year."""
    if not a_period or not b_period:
        return
    if _is_stub(a_period) != _is_stub(b_period):
        raise Blocked(
            f"{a_period} and {b_period} cover different lengths of time; "
            f"comparing them without annualising would be wrong, and "
            f"annualising needs an explicit instruction"
        )


def _is_stub(period: str) -> bool:
    p = period.upper()
    return p.startswith("Q") or "STUB" in p or "MONTH" in p


def guard_positive(name: str, value: Decimal) -> None:
    if value <= 0:
        raise Blocked(f"{name} is {value}; the metric is not meaningful")


# -------------------------------------------------------------------- metrics

def _calc(fn):
    """Run a metric, turning a guard or arithmetic fault into a blocked result."""

    def wrapper(*args, **kwargs) -> MetricResult:
        with localcontext() as ctx:
            ctx.prec = PRECISION
            try:
                return fn(*args, **kwargs)
            except Blocked as exc:
                key, label = fn.__name__.replace("m_", ""), fn.__doc__ or fn.__name__
                return MetricResult(key, label.strip().split("\n")[0], None, "",
                                    "", [], blocked_reason=exc.reason)
            except (DivisionByZero, InvalidOperation) as exc:
                key = fn.__name__.replace("m_", "")
                return MetricResult(key, key, None, "", "", [],
                                    blocked_reason=f"arithmetic fault: {exc}")

    wrapper.__name__ = fn.__name__
    return wrapper


@_calc
def m_issue_size(shares: Input, price: Input) -> MetricResult:
    """Issue size"""
    guard_positive("share count", shares.value)
    value = (shares.value * price.value) / Decimal(10_000_000)
    return MetricResult(
        "issue_size", "Issue size", value, INR_CRORE,
        f"{shares.key} x {price.key} / 1,00,00,000",
        [shares, price],
        note=f"{shares.value:,} shares at INR {price.value} per share",
    )


@_calc
def m_market_cap(post_shares: Input, price: Input, band: str = "upper") -> MetricResult:
    """Implied market capitalisation"""
    guard_positive("post-issue shares", post_shares.value)
    value = (post_shares.value * price.value) / Decimal(10_000_000)
    return MetricResult(
        f"market_cap_{band}", f"Market capitalisation, {band} band", value, INR_CRORE,
        f"{post_shares.key} x {price.key} / 1,00,00,000",
        [post_shares, price],
    )


@_calc
def m_pe(price: Input, eps: Input) -> MetricResult:
    """Price to earnings"""
    guard_denominator("earnings per share", eps.value)
    guard_comparable(price.period, eps.period)
    return MetricResult(
        "pe_ratio", f"P/E on {eps.period or 'stated'} earnings",
        price.value / eps.value, TIMES,
        f"{price.key} / {eps.key}", [price, eps], period=eps.period,
    )


@_calc
def m_price_to_book(price: Input, nav: Input) -> MetricResult:
    """Price to book"""
    guard_denominator("net asset value per share", nav.value)
    return MetricResult(
        "price_to_book", "Price to book", price.value / nav.value, TIMES,
        f"{price.key} / {nav.key}", [price, nav], period=nav.period,
    )


@_calc
def m_margin(profit: Input, revenue: Input, name: str, key: str) -> MetricResult:
    """Margin"""
    guard_denominator("revenue", revenue.value)
    guard_comparable(profit.period, revenue.period)
    return MetricResult(
        key, name, profit.value / revenue.value * Decimal(100), PERCENT,
        f"{profit.key} / {revenue.key} x 100", [profit, revenue], period=profit.period,
    )


@_calc
def m_growth(current: Input, prior: Input, key: str, label: str) -> MetricResult:
    """Growth"""
    guard_denominator("prior period value", prior.value)
    guard_comparable(current.period, prior.period)
    return MetricResult(
        key, label, (current.value - prior.value) / prior.value * Decimal(100),
        PERCENT, f"({current.key} - {prior.key}) / {prior.key} x 100",
        [current, prior], period=f"{prior.period} to {current.period}",
    )


@_calc
def m_cagr(latest: Input, earliest: Input, years: int, key: str, label: str) -> MetricResult:
    """Compound annual growth rate"""
    guard_positive("opening value", earliest.value)
    guard_positive("closing value", latest.value)
    if years <= 0:
        raise Blocked("a growth rate needs at least one year between the periods")
    ratio = latest.value / earliest.value
    value = (ratio ** (Decimal(1) / Decimal(years)) - Decimal(1)) * Decimal(100)
    return MetricResult(
        key, label, value, PERCENT,
        f"({latest.key} / {earliest.key}) ^ (1/{years}) - 1, as a percentage",
        [latest, earliest], period=f"{earliest.period} to {latest.period}",
    )


@_calc
def m_debt_to_equity(debt: Input, equity: Input) -> MetricResult:
    """Debt to equity"""
    guard_denominator("net worth", equity.value)
    return MetricResult(
        "debt_to_equity", "Debt to equity", debt.value / equity.value, TIMES,
        f"{debt.key} / {equity.key}", [debt, equity], period=equity.period,
    )


@_calc
def m_ronw(profit: Input, net_worth: Input) -> MetricResult:
    """Return on net worth"""
    guard_denominator("net worth", net_worth.value)
    guard_comparable(profit.period, net_worth.period)
    return MetricResult(
        "ronw", "Return on net worth",
        profit.value / net_worth.value * Decimal(100), PERCENT,
        f"{profit.key} / {net_worth.key} x 100", [profit, net_worth],
        period=profit.period,
    )


@_calc
def m_share_of(part: Input, whole: Input, key: str, label: str) -> MetricResult:
    """Share of a total"""
    guard_denominator(whole.key, whole.value)
    return MetricResult(
        key, label, part.value / whole.value * Decimal(100), PERCENT,
        f"{part.key} / {whole.key} x 100", [part, whole],
    )


@_calc
def m_stop_loss(price: Input, pct: Decimal = Decimal("5")) -> MetricResult:
    """Stop-loss trigger price"""
    value = price.value * (Decimal(1) - pct / Decimal(100))
    return MetricResult(
        "stop_loss_trigger", f"Stop-loss trigger at {pct}%", value, INR,
        f"{price.key} x (1 - {pct}%)", [price],
    )


@_calc
def m_free_float(post_shares: Input, promoter_pct: Input) -> MetricResult:
    """Free float"""
    guard_positive("post-issue shares", post_shares.value)
    value = Decimal(100) - promoter_pct.value
    return MetricResult(
        "free_float_pct", "Post-issue free float", value, PERCENT,
        f"100 - {promoter_pct.key}", [post_shares, promoter_pct],
        note="non-promoter share of post-issue capital",
    )


@_calc
def m_one_percent_of_capital(post_shares: Input, price: Input) -> MetricResult:
    """One per cent of post-issue capital"""
    guard_positive("post-issue shares", post_shares.value)
    shares = post_shares.value / Decimal(100)
    return MetricResult(
        "one_pct_shares", "1% of post-issue capital", shares, SHARES,
        f"{post_shares.key} / 100", [post_shares, price],
        note=f"worth INR {(shares * price.value / Decimal(10_000_000)).quantize(Decimal('0.01')):,} Cr "
             f"at INR {price.value}",
    )
