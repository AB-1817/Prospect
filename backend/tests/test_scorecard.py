"""The run's self-report, and the one derivation it rests on.

Two things are under test here.

The first is the nil fresh issue. A prospectus for a pure offer for sale
does not print the fresh issue as zero, so the extractor cannot read one,
and the headline issue size would be blocked for want of a figure the
document declined to write. The engine derives the zero from two verified
counts that the prospectus does print -- shares outstanding before and
after -- and only when they agree. These tests pin that it is a derivation
and not a default: remove either count, or make them differ, and nothing is
derived.

The second is the scorecard. Numbers a system reports about itself are the
easiest numbers in any system to make flattering, so these tests are about
what the measures refuse to do: they do not count an unverified figure as
correct, they do not quietly drop the fields the system failed to read, and
they report an unmeasurable criterion as unmeasured rather than as full
marks.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from backend.models.core import ExtractedField, VerificationStatus
from backend.services import scorecard as sc
from backend.services.engine import appraisal as ap
from backend.tests.conftest import RUN


def _drop(db, key: str) -> None:
    db.query(ExtractedField).filter_by(run_id=RUN, field_key=key).delete()
    db.commit()


def _set(db, key: str, canonical: str) -> None:
    row = db.query(ExtractedField).filter_by(run_id=RUN, field_key=key).one()
    row.canonical_text = canonical
    row.canonical_value = float(canonical)
    db.commit()


class TestTheNilFreshIssue:
    def test_a_stated_fresh_issue_is_used_as_read(self, tonbo):
        """Where the document gives a figure, nothing is derived."""
        _set(tonbo, "fresh_issue_shares", "1000000")
        metrics = ap.build(tonbo, RUN).metrics
        assert metrics["total_issue_shares"].value == Decimal("13174046")

    def test_the_issue_size_survives_a_fresh_issue_the_document_will_not_print(
            self, tonbo):
        _drop(tonbo, "fresh_issue_shares")
        metrics = ap.build(tonbo, RUN).metrics
        assert metrics["total_issue_shares"].ok
        assert metrics["issue_size"].ok

    def test_the_derived_total_is_the_offer_for_sale_alone(self, tonbo):
        _drop(tonbo, "fresh_issue_shares")
        metrics = ap.build(tonbo, RUN).metrics
        assert metrics["total_issue_shares"].value == Decimal("12174046")

    def test_it_says_in_the_note_that_the_zero_was_derived(self, tonbo):
        """A reader of the workbook must not mistake this for a reading."""
        _drop(tonbo, "fresh_issue_shares")
        note = ap.build(tonbo, RUN).metrics["total_issue_shares"].note
        assert "derived" in note.lower()
        assert "not applicable" in note.lower()

    def test_it_carries_the_citations_that_prove_it(self, tonbo):
        _drop(tonbo, "fresh_issue_shares")
        metric = ap.build(tonbo, RUN).metrics["total_issue_shares"]
        fresh = next(i for i in metric.inputs if i.key == "fresh_issue_shares")
        assert fresh.source.startswith("derived:")
        assert fresh.page is not None

    def test_nothing_is_derived_when_the_counts_disagree(self, tonbo):
        """Unequal counts mean shares were created. The zero would be false."""
        _drop(tonbo, "fresh_issue_shares")
        _set(tonbo, "post_issue_shares", "58282100")
        metrics = ap.build(tonbo, RUN).metrics
        assert not metrics["total_issue_shares"].ok
        assert "fresh_issue_shares" in metrics["issue_size"].blocked_reason

    @pytest.mark.parametrize("missing", ["pre_issue_shares", "post_issue_shares"])
    def test_nothing_is_derived_from_one_count_alone(self, tonbo, missing):
        _drop(tonbo, "fresh_issue_shares")
        _drop(tonbo, missing)
        assert not ap.build(tonbo, RUN).metrics["total_issue_shares"].ok


@pytest.fixture
def card(tonbo):
    return sc.build(tonbo, RUN, ap.build(tonbo, RUN))


class TestTheScorecard:
    def test_it_reports_all_seven_criteria(self, card):
        assert len(card.measures) == 7

    def test_every_measure_states_its_method_and_its_basis(self, card):
        assert all(m.method and m.basis for m in card.measures)

    def test_every_measure_shows_the_denominator_it_was_counted_over(self, card):
        """A percentage without its denominator cannot be checked."""
        for m in card.measures:
            if m.measured:
                assert m.denominator > 0, m.key

    def test_an_empty_audit_log_is_not_full_marks(self, db):
        """Verifying nothing is not the same as verifying everything."""
        from backend.services.engine.appraisal import Appraisal
        measure = sc.build(db, "run-with-no-events",
                           Appraisal(run_id="run-with-no-events")).get(
            "auditability")
        assert measure.value is None

    def test_productivity_is_reported_as_unmeasured(self, card):
        """The baseline is a person's hours, which are not in this database.

        Reporting zero would be a claim and reporting a target figure would
        be a fabrication, so the measure says it has not been measured and
        names what the team must supply.
        """
        productivity = card.get("productivity")
        assert productivity.value is None
        assert productivity.meets_target is None
        assert productivity.caveats

    def test_numerical_accuracy_is_unmeasured_before_a_release(self, card):
        """It is the workbook's reconciliation, not a second calculation.

        Nothing has been released in this fixture, so there is no saved file
        to read formulas back out of, and the measure says so.
        """
        assert card.get("numerical_accuracy").value is None

    def test_traceability_counts_facts_without_a_page_against_it(self, tonbo):
        row = (tonbo.query(ExtractedField)
               .filter_by(run_id=RUN, field_key="pat_fy26").one())
        row.page, row.quote = None, ""
        tonbo.commit()
        measure = sc.build(tonbo, RUN, ap.build(tonbo, RUN)).get(
            "source_traceability")
        assert measure.value < Decimal(100)
        assert "pat_fy26" in " ".join(measure.caveats)

    def test_a_rule_whose_input_is_missing_is_reported_as_open(self, tonbo):
        _drop(tonbo, "credit_rating")
        measure = sc.build(tonbo, RUN, ap.build(tonbo, RUN)).get(
            "policy_compliance")
        assert "rating_floor" in measure.detail["open"]
        assert any("rating_floor" in c for c in measure.caveats)

    def test_removing_an_input_lowers_the_figure(self, tonbo, card):
        """The measure has to be able to go down, or it measures nothing."""
        before = card.get("policy_compliance").value
        _drop(tonbo, "credit_rating")
        after = sc.build(tonbo, RUN, ap.build(tonbo, RUN)).get(
            "policy_compliance").value
        assert after < before

    def test_a_failed_rule_still_counts_as_concluded(self, card):
        """A rule that fails is the system working, not the system missing.

        Scoring compliance as "rules passed" would reward a tool that
        looked the other way, so pass, fail and conditional all count.
        """
        measure = card.get("policy_compliance")
        failed = measure.detail["by_status"].get("fail", 0)
        conditional = measure.detail["by_status"].get("conditional", 0)
        assert failed + conditional > 0, "the fixture should exercise a non-pass"
        assert measure.numerator >= failed + conditional

    def test_extraction_accuracy_counts_the_fields_the_run_never_read(
            self, card):
        """The denominator is every annotation, not every answer given.

        Scored the other way, a system that returned two fields and got
        both right would report full marks.
        """
        measure = card.get("extraction_accuracy")
        assert measure.denominator >= 40
        assert measure.value < Decimal(100), (
            "the seeded fixture covers only part of the gold set, so a "
            "hundred here would mean the unread fields were not counted")

    def test_it_stamps_the_gold_digest_and_the_policy_hash(self, card):
        assert card.gold_digest and card.policy_hash

    def test_auditability_fails_closed_on_a_broken_chain(self, tonbo):
        from backend.models.core import AuditEvent
        from backend.services import audit
        audit.record(tonbo, RUN, "test.event", actor="t", subject="s",
                     commit=True)
        event = tonbo.query(AuditEvent).filter_by(run_id=RUN).first()
        event.subject = "quietly altered after the fact"
        tonbo.commit()
        measure = sc.build(tonbo, RUN, ap.build(tonbo, RUN)).get("auditability")
        assert measure.value == Decimal(0)
        assert measure.caveats


class TestProductivity:
    """The one measure that needs a person, and must not be invented."""

    def _timing(self, tmp_path, monkeypatch, **body):
        import yaml

        from backend.config import settings
        from backend.services import scorecard as sc_mod

        path = tmp_path / "manual_baseline.yaml"
        path.write_text(yaml.safe_dump({
            "measured": True, "timed_by": "A. Analyst", "timed_on": "2026-12-20",
            "scope": "one section", "tasks": [{"task": "draft", "minutes": 120}],
            "caveats": [], **body}), encoding="utf-8")
        monkeypatch.setattr(settings, "storage_dir", tmp_path)
        return sc_mod

    def test_without_a_timing_it_reports_not_measured(self, tonbo_full):
        m = sc.build(tonbo_full, RUN, ap.build(tonbo_full, RUN)).get("productivity")
        assert m.value is None
        assert not m.measured
        assert "manual_baseline.yaml" in m.caveats[0]

    def test_a_timing_on_a_seeded_run_is_held_rather_than_reported(
            self, tonbo_full, tmp_path, monkeypatch):
        """A seeded run replayed annotations; it did not read the document."""
        self._timing(tmp_path, monkeypatch)
        from backend.models.core import ExtractedField
        from backend.services.extractor.annotations import ANNOTATOR

        tonbo_full.query(ExtractedField).first().model_name = ANNOTATOR
        tonbo_full.commit()
        m = sc.build(tonbo_full, RUN, ap.build(tonbo_full, RUN)).get("productivity")
        assert m.value is None
        assert "seeded" in m.caveats[0]
        assert "120 minutes is on file" in m.caveats[1]

    def test_a_timing_on_a_live_run_is_reported_with_both_numbers(
            self, tonbo_full, tmp_path, monkeypatch):
        self._timing(tmp_path, monkeypatch)
        from backend.services import audit

        audit.record(tonbo_full, RUN, "run.created", actor="t", commit=True)
        audit.record(tonbo_full, RUN, "output.generated", actor="t", commit=True)
        m = sc.build(tonbo_full, RUN, ap.build(tonbo_full, RUN)).get("productivity")
        assert m.value is not None and 0 <= m.value <= 100
        assert "A. Analyst" in m.caveats[0]
        assert "120 minutes by hand" in m.caveats[0]
        assert m.detail["manual_minutes"] == 120

    def test_a_file_that_says_it_is_not_measured_is_not_used(
            self, tonbo_full, tmp_path, monkeypatch):
        self._timing(tmp_path, monkeypatch, measured=False)
        m = sc.build(tonbo_full, RUN, ap.build(tonbo_full, RUN)).get("productivity")
        assert m.value is None

    def test_machine_time_stops_at_the_release(self, tonbo_full):
        """Not at the last event: a correction a day later is not machine time."""
        from datetime import timedelta

        from backend.models.core import AuditEvent
        from backend.services import audit

        audit.record(tonbo_full, RUN, "run.created", actor="t", commit=True)
        audit.record(tonbo_full, RUN, "output.generated", actor="t", commit=True)
        audit.record(tonbo_full, RUN, "field.corrected", actor="t", commit=True)
        late = tonbo_full.query(AuditEvent).order_by(AuditEvent.seq.desc()).first()
        late.at = late.at + timedelta(days=1)
        tonbo_full.commit()

        m = sc.build(tonbo_full, RUN, ap.build(tonbo_full, RUN)).get("productivity")
        assert m.detail["machine_seconds"] < 60
        assert m.detail["machine_seconds_measured_to"] == "the first release"
