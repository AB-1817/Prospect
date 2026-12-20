"""Litigation, related parties and the audit opinion.

A quantitative check has a number or it does not. A qualitative one has a
worse failure mode: finding no passage about litigation and reporting the
company as clear. Most of these tests exist to stop that.
"""

from __future__ import annotations

import pytest

from backend.services import disclosure as d
from backend.services.engine import appraisal as ap_mod
from backend.tests.conftest import RUN, add_fields


class TestReadingOneSentence:
    @pytest.mark.parametrize("sentence", [
        "As of the date of this Red Herring Prospectus, there are no "
        "outstanding criminal proceedings initiated against our Company.",
        "There are no qualifications in the auditors' reports.",
        "Nil",
    ])
    def test_a_plain_denial_is_a_denial(self, sentence):
        assert d.classify(sentence) == d.DISCLOSED_NONE

    @pytest.mark.parametrize("sentence", [
        "Except as stated below, there is no outstanding material civil "
        "litigation initiated against our Company.",
        "Save as disclosed below, there are no proceedings.",
        "The details are set out in the table below.",
        "Our Company has the following outstanding tax matters.",
    ])
    def test_a_carve_out_means_there_are_items(self, sentence):
        """The dangerous one: it contains a denial and is not one."""
        assert d.classify(sentence) == d.DISCLOSED_ITEMS_FOUND

    @pytest.mark.parametrize("sentence", [
        "", "   ", None,
        "The Company is subject to the Companies Act, 2013.",
    ])
    def test_anything_less_than_plain_goes_to_a_person(self, sentence):
        assert d.classify(sentence) == d.NEEDS_REVIEW


class TestTheStateOfAnArea:
    @pytest.fixture
    def ap(self, tonbo):
        return ap_mod.build(tonbo, RUN)

    def test_nothing_attempted_is_not_assessed(self, ap):
        areas = {a.key: a for a in d.assess(ap, {})}
        assert areas["litigation"].state == d.NOT_ASSESSED
        assert "no reading was attempted" in areas["litigation"].meaning

    def test_read_and_not_found_is_not_the_same_as_none(self, ap):
        """The distinction this module exists for."""
        areas = {a.key: a for a in d.assess(ap, {
            "litigation_criminal_company": "missing",
            "litigation_civil_company": "missing",
            "litigation_statutory_company": "missing"})}
        area = areas["litigation"]
        assert area.state == d.NO_DISCLOSURE_FOUND
        assert area.state != d.DISCLOSED_NONE
        assert "not a finding that there are none" in area.meaning

    def test_a_refused_reading_needs_review(self, ap):
        areas = {a.key: a for a in d.assess(ap, {
            "litigation_criminal_company": "failed"})}
        assert areas["litigation"].state == d.NEEDS_REVIEW

    def test_one_category_with_items_colours_the_whole_area(self, tonbo):
        """Two denials and one carve-out is not a clean bill of health."""
        add_fields(tonbo, {
            "litigation_criminal_company": (
                "Criminal", "there are no outstanding criminal proceedings",
                None, None, None, 448, "there are no outstanding criminal"),
            "litigation_civil_company": (
                "Civil", "Except as stated below, there is no outstanding "
                "material civil litigation", None, None, None, 448,
                "Except as stated below, there is no outstanding"),
        })
        ap = ap_mod.build(tonbo, RUN)
        area = next(a for a in d.assess(ap, {}) if a.key == "litigation")
        assert area.state == d.DISCLOSED_ITEMS_FOUND
        assert "2" in area.detail or "1 of 3" in area.detail

    def test_the_sentence_that_decided_it_is_the_one_quoted(self, tonbo):
        """Quoting a different category's denial would read as a denial."""
        add_fields(tonbo, {
            "litigation_criminal_company": (
                "Criminal", "there are no outstanding criminal proceedings",
                None, None, None, 448, "there are no outstanding criminal"),
            "litigation_civil_company": (
                "Civil", "Except as stated below, there is material civil "
                "litigation", None, None, None, 448, "Except as stated below"),
        })
        ap = ap_mod.build(tonbo, RUN)
        area = next(a for a in d.assess(ap, {}) if a.key == "litigation")
        assert "Except as stated below" in area.decisive["text"]

    def test_every_area_says_where_a_person_reads_it(self, ap):
        for area in d.assess(ap, {}):
            assert area.read_it_at
            assert area.questions

    def test_no_state_reads_as_reassurance(self, ap):
        for state, meaning in d.MEANING.items():
            assert "clear" not in meaning.lower()
            assert "no risk" not in meaning.lower()


class TestTheRiskFlags:
    def test_the_areas_reach_the_risk_screen_with_their_state(self, tonbo):
        from backend.services import risk

        flags = {f.key: f for f in risk.assess(ap_mod.build(tonbo, RUN), {})}
        for key in ("litigation", "related_party", "audit_opinion"):
            assert flags[key].status == "not_assessed"
            assert "NOT_ASSESSED" in flags[key].finding

    def test_a_disclosure_of_items_is_raised_not_cleared(self, tonbo):
        from backend.services import risk

        add_fields(tonbo, {"litigation_civil_company": (
            "Civil", "Except as stated below, there is material civil "
            "litigation", None, None, None, 448, "Except as stated below")})
        flags = {f.key: f for f in risk.assess(ap_mod.build(tonbo, RUN), {})}
        assert flags["litigation"].status == "raised"
        assert flags["litigation"].questions
