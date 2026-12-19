"""The calculation engine.

The expected values here are the ones published in the Tonbo offer
documents. A metric passes only when Decimal arithmetic on unrounded inputs
reproduces the printed figure exactly.
"""

from decimal import Decimal as D

import pytest

from backend.services.engine.calc import (
    Blocked,
    Input,
    guard_comparable,
    guard_denominator,
    m_cagr,
    m_debt_to_equity,
    m_free_float,
    m_growth,
    m_issue_size,
    m_margin,
    m_market_cap,
    m_one_percent_of_capital,
    m_pe,
    m_price_to_book,
    m_ronw,
    m_share_of,
    m_stop_loss,
)

PRICE = Input("price_band_upper", D("700"), "INR", source="Price band ad", page=1)
POST_SHARES = Input("post_issue_shares", D("57282100"), "SHARES", source="RHP", page=106)
OFS = Input("offer_for_sale_shares", D("12174046"), "SHARES", source="RHP", page=84)
EPS = Input("diluted_eps_fy26", D("8.88"), "INR", period="FY2026", source="RHP", page=138)


class TestAgainstPublishedFigures:
    """These numbers appear in the RHP and the price band advertisement."""

    def test_issue_size_is_852_18_crore(self):
        assert m_issue_size(OFS, PRICE).value.quantize(D("0.01")) == D("852.18")

    def test_market_cap_is_4009_75_crore(self):
        assert m_market_cap(POST_SHARES, PRICE).value.quantize(D("0.01")) == D("4009.75")

    def test_pe_at_the_cap_price_is_78_83(self):
        assert m_pe(PRICE, EPS).value.quantize(D("0.01")) == D("78.83")

    def test_pe_at_the_floor_price_is_74_89(self):
        floor = Input("price_band_lower", D("665"), "INR")
        assert m_pe(floor, EPS).value.quantize(D("0.01")) == D("74.89")

    def test_stop_loss_at_five_percent_is_665(self):
        assert m_stop_loss(PRICE).value == D("665.00")

    def test_one_percent_of_capital_is_572821_shares(self):
        assert m_one_percent_of_capital(POST_SHARES, PRICE).value == D("572821")


class TestExactArithmetic:
    def test_values_are_not_rounded_in_storage(self):
        r = m_pe(PRICE, EPS)
        assert str(r.value).startswith("78.8288")   # 700 / 8.88 recurs

    def test_rounding_happens_only_on_display(self):
        r = m_pe(PRICE, EPS)
        assert r.display() == "78.83x" and r.value != D("78.83")

    def test_no_binary_floating_point_drift(self):
        a = Input("a", D("0.1"), "INR_CRORE")
        b = Input("b", D("0.2"), "INR_CRORE")
        r = m_share_of(a, b, "k", "l")
        assert r.value == D("50")


class TestLineage:
    def test_a_metric_records_the_fields_it_consumed(self):
        r = m_market_cap(POST_SHARES, PRICE)
        assert {i.key for i in r.inputs} == {"post_issue_shares", "price_band_upper"}

    def test_inputs_carry_their_source_and_page(self):
        r = m_market_cap(POST_SHARES, PRICE)
        by_key = {i.key: i for i in r.inputs}
        assert by_key["post_issue_shares"].page == 106
        assert by_key["post_issue_shares"].source == "RHP"

    def test_the_formula_is_recorded_as_written(self):
        assert "/ 1,00,00,000" in m_market_cap(POST_SHARES, PRICE).formula

    def test_a_metric_serialises_with_its_lineage(self):
        d = m_pe(PRICE, EPS).to_dict()
        assert d["status"] == "computed" and len(d["inputs"]) == 2
        assert d["formula"] and d["value"]


class TestGuardsRefuse:
    """A guard returns a blocked metric with a reason. It never guesses."""

    def test_pe_on_negative_earnings(self):
        loss = Input("eps", D("-3.10"), "INR", period="Q1FY2027")
        r = m_pe(PRICE, loss)
        assert not r.ok and "negative" in r.blocked_reason

    def test_pe_on_zero_earnings(self):
        r = m_pe(PRICE, Input("eps", D("0"), "INR", period="FY2026"))
        assert not r.ok and "zero" in r.blocked_reason

    def test_growth_across_a_stub_and_a_full_year(self):
        q1 = Input("rev_q1", D("360.08"), "INR_CRORE", period="Q1FY2027")
        fy = Input("rev_fy26", D("3626.48"), "INR_CRORE", period="FY2026")
        r = m_growth(q1, fy, "g", "Growth")
        assert not r.ok and "different lengths of time" in r.blocked_reason

    def test_margin_on_zero_revenue(self):
        r = m_margin(Input("pat", D("50"), "INR_CRORE"),
                     Input("rev", D("0"), "INR_CRORE"), "Margin", "m")
        assert not r.ok

    def test_price_to_book_on_negative_net_worth(self):
        r = m_price_to_book(PRICE, Input("nav", D("-12"), "INR"))
        assert not r.ok and "negative" in r.blocked_reason

    def test_cagr_needs_a_positive_opening_value(self):
        r = m_cagr(Input("a", D("100"), "INR_CRORE"),
                   Input("b", D("0"), "INR_CRORE"), 2, "c", "CAGR")
        assert not r.ok

    def test_a_blocked_metric_has_no_value(self):
        r = m_pe(PRICE, Input("eps", D("0"), "INR"))
        assert r.value is None and r.display() == "-"

    def test_guard_comparable_allows_two_full_years(self):
        guard_comparable("FY2025", "FY2026")      # must not raise

    def test_guard_denominator_raises_on_zero(self):
        with pytest.raises(Blocked):
            guard_denominator("x", D("0"))


class TestOtherMetrics:
    def test_margin(self):
        r = m_margin(Input("pat", D("50.88"), "INR_CRORE", period="FY2026"),
                     Input("rev", D("362.648"), "INR_CRORE", period="FY2026"),
                     "PAT margin", "pat_margin")
        assert r.value.quantize(D("0.01")) == D("14.03")

    def test_debt_to_equity(self):
        r = m_debt_to_equity(Input("debt", D("100"), "INR_CRORE"),
                             Input("nw", D("400"), "INR_CRORE"))
        assert r.value == D("0.25")

    def test_ronw(self):
        r = m_ronw(Input("pat", D("50.88"), "INR_CRORE", period="FY2026"),
                   Input("nw", D("610.84"), "INR_CRORE", period="FY2026"))
        assert r.value.quantize(D("0.01")) == D("8.33")

    def test_free_float(self):
        r = m_free_float(POST_SHARES, Input("promoter_post", D("14.56"), "PERCENT"))
        assert r.value == D("85.44")

    def test_anchor_share_of_issue(self):
        r = m_share_of(Input("anchor", D("255.36"), "INR_CRORE"),
                       Input("issue", D("852.18"), "INR_CRORE"),
                       "anchor_share", "Anchor share of issue")
        assert r.value.quantize(D("0.01")) == D("29.97")

    def test_cagr_over_two_years(self):
        r = m_cagr(Input("rev26", D("362.648"), "INR_CRORE", period="FY2026"),
                   Input("rev24", D("428.189"), "INR_CRORE", period="FY2024"),
                   2, "rev_cagr", "Revenue CAGR")
        assert r.value < 0          # revenue fell over the period
