"""Naming the parties the group concentration cap depends on.

The cap is on exposure to one group. Naming the group is what a document
can settle; the exposure is in the bank's books. These tests mostly guard
the line between the two.
"""

from __future__ import annotations

import pytest

from backend.services import entities
from backend.services.engine import appraisal as ap_mod
from backend.tests.conftest import RUN, add_fields

COVER = "OUR PROMOTERS: ANKIT KUMAR, ARVIND KONDANGI LAKSHMIKUMAR AND CECILIA D'SOUZA"


class TestReadingNames:
    def test_a_printed_list_becomes_separate_names(self):
        assert entities.names_in(COVER) == [
            "ANKIT KUMAR", "ARVIND KONDANGI LAKSHMIKUMAR", "CECILIA D'SOUZA"]

    def test_the_label_is_not_a_name(self):
        assert "OUR PROMOTERS" not in " ".join(entities.names_in(COVER))

    def test_a_sentence_of_prose_yields_no_names(self):
        """A denial is not a list of companies."""
        assert entities.names_in(
            "Our Group Companies have no business interests in our Company") == []

    def test_nothing_in_nothing_out(self):
        assert entities.names_in(None) == [] and entities.names_in("") == []

    @pytest.mark.parametrize("written,expected", [
        ("Tonbo Imaging India Limited", "tonbo imaging india"),
        ("Tonbo Imaging India Pvt. Ltd.", "tonbo imaging india"),
        ("TONBO IMAGING INDIA LIMITED", "tonbo imaging india"),
    ])
    def test_a_name_normalises_for_matching(self, written, expected):
        """A bank's records punctuate differently from a prospectus."""
        assert entities.Entity(written, "x", "k").normalised == expected


class TestTheRegistry:
    @pytest.fixture
    def ap(self, tonbo):
        add_fields(tonbo, {"promoters": ("Promoters", COVER, None, None, None,
                                         1, COVER)})
        return ap_mod.build(tonbo, RUN)

    def test_it_names_the_issuer_and_the_promoters(self, ap):
        roles = {e.role for e in entities.registry(ap)}
        assert roles == {"issuer", "promoter"}
        assert len(entities.registry(ap)) == 4

    def test_every_name_carries_the_page_it_was_read_from(self, ap):
        for entity in entities.registry(ap):
            assert entity.page and entity.quote and entity.field_key

    def test_the_same_party_is_not_listed_twice(self, tonbo):
        add_fields(tonbo, {"promoters": (
            "Promoters", "Tonbo Imaging India Limited, Tonbo Imaging India Ltd.",
            None, None, None, 1, "Tonbo Imaging India Limited")})
        names = [e.normalised for e in entities.registry(ap_mod.build(tonbo, RUN))]
        assert len(names) == len(set(names))

    def test_without_a_promoter_field_it_still_names_the_issuer(self, tonbo):
        found = entities.registry(ap_mod.build(tonbo, RUN))
        assert [e.role for e in found] == ["issuer"]


class TestWhatItRefusesToDo:
    @pytest.fixture
    def note(self, tonbo):
        add_fields(tonbo, {"promoters": ("Promoters", COVER, None, None, None,
                                         1, COVER)})
        return entities.group_exposure_note(ap_mod.build(tonbo, RUN))

    def test_it_does_not_invent_a_group_exposure(self, note):
        """Allocating an aggregate across parties would pass or fail the cap
        for no reason at all."""
        assert "will not estimate it" in note["what_is_missing"]
        assert "manual review" in note["so_the_check"]
        assert not any("exposure_cr" in k for k in note)

    def test_it_says_what_is_missing_and_who_has_it(self, note):
        assert "the bank's own exposure" in note["what_is_missing"]
        assert note["named"] == 4

    def test_it_points_at_the_section_rather_than_retyping_the_list(self, note):
        assert "does not retype the list" in note["group_companies"]["note"]
