"""Unit handling. A factor-of-a-hundred error here is an investment error."""

from decimal import Decimal

import pytest

from backend.services.engine.units import (
    INR,
    INR_CRORE,
    PERCENT,
    SHARES,
    TIMES,
    UnitMismatch,
    normalise,
    plausible,
    sniff_unit,
)


class TestNormalise:
    def test_million_to_crore(self):
        assert normalise(508.80, "INR_MILLION").value == Decimal("50.880")

    def test_one_number_three_ways(self):
        a = normalise("5531.59", "INR_MILLION").value
        b = normalise("553.159", "INR_CRORE").value
        c = normalise("55315.9", "INR_LAKH").value
        assert a == b == c

    def test_per_share_is_never_scaled(self):
        q = normalise(700, "INR")
        assert q.value == Decimal("700") and q.unit == INR

    def test_dimensionless_units_pass_through(self):
        assert normalise(78.83, "TIMES").unit == TIMES
        assert normalise(29.97, "PERCENT").unit == PERCENT
        assert normalise(57282100, "SHARES").unit == SHARES

    def test_records_what_it_converted_from(self):
        q = normalise(508.80, "INR_MILLION")
        assert q.converted and "INR_MILLION" in q.note() and "INR_CRORE" in q.note()

    def test_refuses_a_value_with_no_unit(self):
        with pytest.raises(UnitMismatch):
            normalise(100, None)

    def test_refuses_an_unknown_unit(self):
        with pytest.raises(UnitMismatch):
            normalise(100, "DOUBLOONS")

    def test_refuses_a_non_number(self):
        with pytest.raises(UnitMismatch):
            normalise("not a number", "INR_CRORE")

    def test_no_floating_point_drift(self):
        # 0.1 + 0.2 != 0.3 in binary floating point; Decimal is why we are here
        total = normalise(1, "INR_MILLION").value * 3
        assert total == Decimal("0.3")


class TestSniff:
    def test_reads_a_table_header(self):
        assert sniff_unit("Particulars (in Rs. million)") == "INR_MILLION"
        assert sniff_unit("Amount (in crore)") == "INR_CRORE"
        assert sniff_unit("Growth (%)") == "PERCENT"

    def test_returns_none_when_silent(self):
        assert sniff_unit("Particulars Amount Total") is None


class TestPlausible:
    def test_accepts_a_matching_unit(self):
        ok, _ = plausible("INR_MILLION", "Revenue (in Rs. million) 3,626.48")
        assert ok

    def test_catches_crore_declared_on_a_million_page(self):
        # one crore is ten million, so this is a ten-fold error
        ok, why = plausible("INR_CRORE", "Revenue (in Rs. million) 3,626.48")
        assert not ok and "factor of 10" in why

    def test_catches_the_hundred_fold_lakh_mistake(self):
        # one crore is a hundred lakh: the classic silent error
        ok, why = plausible("INR_CRORE", "Net worth (in lakh) 55,315.9")
        assert not ok and "factor of 100" in why

    def test_accepts_when_the_page_states_no_unit(self):
        ok, _ = plausible("INR_CRORE", "Revenue Total Particulars")
        assert ok

    def test_rejects_a_missing_unit(self):
        ok, _ = plausible(None, "anything")
        assert not ok
