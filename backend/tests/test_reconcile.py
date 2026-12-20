"""Reconciling against the supplied sample working."""

from __future__ import annotations

from decimal import Decimal

import pytest

from backend import reconcile
from backend.services.extractor.annotations import _same


class TestComparingTwoReadings:
    def test_a_defined_term_gloss_is_not_a_different_fact(self):
        """A prospectus writes ("BSE") the first time it names BSE. Left in,
        the gloss defeats the containment rule from both directions, which
        scored a correct reading of the listing exchanges as a wrong one."""
        assert _same(None, None,
                     'BSE Limited (\u201cBSE\u201d) and National Stock '
                     'Exchange of India Limited (\u201cNSE\u201d)',
                     "BSE Limited and National Stock Exchange of India Limited")

    def test_a_real_difference_still_fails(self):
        assert not _same(None, None, "BSE Limited", "NSE Limited")
        assert not _same(Decimal("700"), Decimal("665"), "700", "665")

    def test_a_trailing_qualifier_is_still_the_same_grade(self):
        assert _same(None, None, "Crisil BBB+/Stable (Assigned)",
                     "Crisil BBB+/Stable")


class TestTheReconciliation:
    """Run against the real sample when it is present."""

    @pytest.fixture(autouse=True)
    def _needs_the_sample(self):
        if not reconcile.sample_path().exists():
            pytest.skip(f"{reconcile.sample_path().name} is not on this machine")

    def test_the_samples_broken_cells_are_counted_not_skipped(self):
        """10 cells of the supplied workbook are #REF!. A comparison that
        quietly ignored them would overstate agreement."""
        _, broken = reconcile.read_sample()
        assert broken > 0

    def test_every_compared_figure_is_reported(self, db=None):
        from backend.db import SessionLocal

        session = SessionLocal()
        try:
            report = reconcile.reconcile(session, "run-tonbo-demo")
        finally:
            session.close()
        assert len(report["lines"]) == len(reconcile.COMPARE)
        assert report["counts"][reconcile.DIFFERS] == 0, [
            line for line in report["lines"]
            if line["outcome"] == reconcile.DIFFERS]

    def test_agreeing_within_tolerance_is_reported_apart_from_being_identical(self):
        from backend.db import SessionLocal

        session = SessionLocal()
        try:
            report = reconcile.reconcile(session, "run-tonbo-demo")
        finally:
            session.close()
        assert report["identical"] >= 1
        # The P/E pair and EPS differ in the last decimals, and saying "13 of
        # 13 agree" without saying which were identical would be a smaller
        # truth than the file supports.
        assert report["equal_only_within_tolerance"]
        assert report["why_those_differ_slightly"]

    def test_the_sample_is_not_treated_as_an_answer_key(self):
        from backend.db import SessionLocal

        session = SessionLocal()
        try:
            report = reconcile.reconcile(session, "run-tonbo-demo")
        finally:
            session.close()
        assert "not primary factual evidence" in report["standing_of_the_sample"]
