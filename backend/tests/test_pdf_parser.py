import pytest

from backend.services.parser.pdf_parser import build_page_labels, invert_labels, load

RHP = "data/sources/02_Public_Input_Data/Tonbo imaging India limited RHP.pdf"


@pytest.fixture(scope="module")
def rhp():
    return load(RHP)


def test_page_count(rhp):
    assert rhp.page_count == 554


def test_rhp_is_digital_not_scanned(rhp):
    assert rhp.scanned_ratio() == 0.0


def test_words_carry_boxes(rhp):
    words = rhp.page(340).words
    assert words and all(w.x1 >= w.x0 and w.y1 >= w.y0 for w in words)


class TestPageLabels:
    """A citation must name the page a reader turns to, not our array index."""

    def test_printed_number_trails_pdf_index(self, rhp):
        labels = build_page_labels(rhp)
        assert labels[340] == 335
        assert labels[327] == 322

    def test_round_trip(self, rhp):
        labels = build_page_labels(rhp)
        assert invert_labels(labels)[335] == 340

    def test_front_matter_has_no_printed_number(self, rhp):
        labels = build_page_labels(rhp)
        assert labels[1] == 1
