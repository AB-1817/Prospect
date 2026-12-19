"""Routing must put the right pages in front of the model.

The whole accuracy argument rests on this: a field is read from the few
pages that can hold it, so a lookalike figure elsewhere is never in view.
"""

import pytest

from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.extractor.router import MAX_PAGES, route_field
from backend.services.parser.pdf_parser import load
from backend.services.parser.section_map import build_section_map, find_section

RHP = "data/sources/02_Public_Input_Data/Tonbo imaging India limited RHP.pdf"


@pytest.fixture(scope="module")
def ctx():
    doc = load(RHP)
    return doc, build_section_map(doc), load_catalogue(), {}


class TestSectionMap:
    def test_finds_the_major_sections(self, ctx):
        _, sections, _, _ = ctx
        for needle in ["BASIS FOR OFFER PRICE", "CAPITAL STRUCTURE",
                       "OBJECTS OF THE OFFER", "THE OFFER", "RESTATED"]:
            assert find_section(sections, needle) is not None, needle

    def test_ranges_are_ordered_and_non_empty(self, ctx):
        _, sections, _, _ = ctx
        for s in sections:
            assert s.pdf_start <= s.pdf_end
            assert s.printed_start <= s.printed_end

    def test_capital_structure_starts_at_printed_106(self, ctx):
        _, sections, _, _ = ctx
        assert find_section(sections, "CAPITAL STRUCTURE").printed_start == 106


class TestRouting:
    def test_never_exceeds_the_window(self, ctx):
        doc, sections, cat, cache = ctx
        for spec in cat:
            assert len(route_field(doc, spec, sections, cache).pages) <= MAX_PAGES

    def test_routes_a_tiny_fraction_of_the_document(self, ctx):
        doc, sections, cat, cache = ctx
        pages = route_field(doc, cat.by_key("pat_fy26"), sections, cache).pages
        assert len(pages) / doc.page_count < 0.02

    def test_pat_reaches_the_profit_and_loss_statement(self, ctx):
        doc, sections, cat, cache = ctx
        pages = route_field(doc, cat.by_key("pat_fy26"), sections, cache).pages
        assert any("508.80" in doc.page(p).text for p in pages)

    def test_the_price_band_is_not_sought_in_the_prospectus(self, ctx):
        """A Red Herring Prospectus cannot state the price band.

        It is settled after the document is filed, so the prospectus carries
        a placeholder where the figure will go. The catalogue therefore sends
        these fields to the exchange filing. Pointing them at the prospectus
        would show a model a page of "[*]" and invite it to read one of them
        as a number.
        """
        _, _, cat, _ = ctx
        for key in ("price_band_lower", "price_band_upper", "lot_size",
                    "employee_discount", "issue_open_date", "issue_close_date"):
            assert cat.by_key(key).source == "exchange", key

    def test_the_prospectus_really_does_withhold_the_price_band(self, ctx):
        """The claim above is checked against the document, not assumed."""
        doc, sections, _, _ = ctx
        basis = find_section(sections, "BASIS FOR OFFER PRICE")
        window = range(basis.pdf_start, min(basis.pdf_end, basis.pdf_start + 12) + 1)
        text = " ".join(doc.page(p).text for p in window)
        assert "Price Band" in text          # the term is there
        assert "[\u25cf]" in text            # and the figure is not

    def test_every_field_routes_somewhere(self, ctx):
        doc, sections, cat, cache = ctx
        for spec in cat:
            assert route_field(doc, spec, sections, cache).pages, spec.key


class TestCatalogue:
    def test_keys_are_unique(self):
        cat = load_catalogue()
        keys = [s.key for s in cat]
        assert len(keys) == len(set(keys))

    def test_digest_is_stable(self):
        assert load_catalogue().digest == load_catalogue().digest

    def test_numeric_fields_declare_a_unit(self):
        for spec in load_catalogue():
            if spec.is_numeric:
                assert spec.unit, f"{spec.key} has no unit"


# ------------------------------------------------ corroborating sources

class TestCorroboration:
    """A field may be stated twice, and the system must observe that.

    `source` is where a field is authoritatively stated. `corroborate` lists
    further tiers that state the same thing independently. Reading both is
    the only way the system can know that two sources agree rather than
    assuming it -- and the two readings go to the conflict scanner like any
    other pair, so a corroborating source can confirm a reading or stop it,
    never quietly override it.
    """

    def test_a_field_is_sought_in_its_own_source(self):
        spec = load_catalogue().by_key("pat_fy26")
        assert spec.sought_in("rhp")

    def test_a_field_is_not_sought_in_an_unrelated_tier(self):
        spec = load_catalogue().by_key("pat_fy26")
        assert not spec.sought_in("anchor")

    def test_a_corroborating_tier_is_also_sought(self):
        from backend.services.extractor.field_catalogue import FieldSpec

        spec = FieldSpec(key="k", label="K", group="g", type="number",
                         criticality="critical", source="exchange", hint="",
                         corroborate=("price_band_ad",))
        assert spec.sought_in("exchange")
        assert spec.sought_in("price_band_ad")

    def test_corroboration_does_not_change_which_source_is_authoritative(self):
        """The hierarchy still decides. Corroboration only adds a witness."""
        from backend.services.extractor.field_catalogue import FieldSpec

        spec = FieldSpec(key="k", label="K", group="g", type="number",
                         criticality="critical", source="exchange", hint="",
                         corroborate=("price_band_ad",))
        assert spec.source == "exchange"

    def test_no_field_lists_its_own_source_as_a_corroborator(self):
        """That would read one document twice and call the result agreement."""
        for spec in load_catalogue():
            assert spec.source not in spec.corroborate, spec.key
