"""The verification gate must accept true quotes and reject invented ones."""

import pytest

from backend.services.parser.locator import locate_quote, number_present, numbers_in
from backend.services.parser.pdf_parser import load, normalise_text

RHP = "data/sources/02_Public_Input_Data/Tonbo imaging India limited RHP.pdf"


@pytest.fixture(scope="module")
def rhp():
    return load(RHP)


class TestNormalise:
    def test_folds_currency_and_dashes(self):
        assert "inr" in normalise_text("₹700")
        assert normalise_text("FY\u20132026") == "fy-2026"

    def test_strips_digit_grouping(self):
        assert "57282100" in normalise_text("5,72,82,100")

    def test_rejoins_hyphenated_linebreak(self):
        assert normalise_text("hyphen-\nated") == "hyphenated"


class TestNumberPresent:
    def test_matches_trailing_zeros(self):
        assert number_present("profit 508.80", 508.8)
        assert number_present("profit 508.8", "508.80")

    def test_matches_indian_grouping(self):
        assert number_present("shares 5,72,82,100 of face value", 57282100)

    def test_rejects_absent_number(self):
        assert not number_present("profit 508.80", 999.99)

    def test_does_not_match_substring_of_larger_number(self):
        assert not number_present("total 1508.80 crore", 508.80)

    def test_numbers_in_strips_commas(self):
        assert numbers_in("a 1,234.5 b 67") == ["1234.5", "67"]


class TestLocateQuote:
    def test_finds_plain_sentence(self, rhp):
        m = locate_quote(rhp.page(340), "Restated Balance as at April 1, 2025")
        assert m.found and m.score == 100.0 and m.bbox is not None

    def test_finds_table_row_split_by_empty_cells(self, rhp):
        # the label and its figure share a row but are not adjacent in the
        # text stream; a row-aware match is the only way to see it
        m = locate_quote(rhp.page(340), "Profit for the year 508.80")
        assert m.found and m.method == "row"
        assert number_present(m.matched_text, 508.80)

    def test_rejects_invented_quote(self, rhp):
        m = locate_quote(rhp.page(340), "The company reported record growth in defence exports")
        assert not m.found

    def test_rejects_real_label_with_wrong_figure(self, rhp):
        m = locate_quote(rhp.page(340), "Profit for the year 999.99")
        assert not m.found

    def test_rejects_quote_from_a_different_page(self, rhp):
        m = locate_quote(rhp.page(10), "Profit for the year 508.80")
        assert not m.found

    def test_bbox_lies_inside_the_page(self, rhp):
        page = rhp.page(340)
        m = locate_quote(page, "Profit for the year 508.80")
        b = m.bbox
        assert 0 <= b["x0"] < b["x1"] <= page.width
        assert 0 <= b["y0"] < b["y1"] <= page.height
