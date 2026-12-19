"""The verification gate.

These tests are the system's central claim in executable form: a value that
cannot prove where it came from does not become a number in any output,
however sure the model was.
"""

from decimal import Decimal

import pytest

from backend.services.extractor.contract import Extraction
from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.extractor.verifier import second_pass_agrees, verify
from backend.services.parser.pdf_parser import build_page_labels, invert_labels, load

RHP = "data/sources/02_Public_Input_Data/Tonbo imaging India limited RHP.pdf"
ROUTED = [94, 328, 334, 335, 340, 342]
TRUTH = dict(found=True, value="508.80", unit="INR_MILLION", period="FY2026",
             page=329, quote="Profit for the year 508.80", confidence=0.95)


@pytest.fixture(scope="module")
def gate():
    doc = load(RHP)
    labels = build_page_labels(doc)
    inverse = invert_labels(labels)
    spec = load_catalogue().by_key("pat_fy26")

    def run(**overrides):
        payload = {**TRUTH, **overrides}
        return verify(spec, Extraction(**payload), doc, ROUTED, labels, inverse)

    run.doc, run.labels, run.inverse = doc, labels, inverse
    return run


class TestAccepts:
    def test_a_true_claim_passes(self, gate):
        assert gate().passed

    def test_it_recovers_the_box_around_the_quote(self, gate):
        assert gate().bbox is not None

    def test_it_converts_to_the_canonical_unit(self, gate):
        r = gate()
        assert r.canonical_value == Decimal("50.880")
        assert r.canonical_unit == "INR_CRORE"

    def test_it_records_the_printed_page_a_reader_would_turn_to(self, gate):
        assert gate().printed_page == 329

    def test_a_pdf_index_is_accepted_where_no_page_prints_that_number(self, gate):
        """This prospectus prints no number above 549, so 553 can only be an index.

        A reader citing it has made a near miss rather than a fabrication,
        and the gate reads it as the one thing it can be. The distinction
        matters because the document's printed numbers and its pdf indices
        overlap everywhere else.
        """
        assert 553 not in gate.inverse
        assert gate.labels[553] == 548
        r = verify(load_catalogue().by_key("issuer_name"),
                   Extraction(found=True, value="Tonbo Imaging India Limited",
                              page=553, quote="TONBO IMAGING INDIA LIMITED",
                              confidence=0.9),
                   gate.doc, [552, 553, 554], gate.labels, gate.inverse)
        assert r.pdf_page == 553


class TestRejects:
    """Each of these is a value that must never reach an output."""

    def test_invented_quote(self, gate):
        r = gate(quote="PAT for fiscal 2026 stood at 508.80", confidence=0.99)
        assert not r.passed and r.failed_check == "quote_on_page"

    def test_real_quote_but_the_number_is_not_in_it(self, gate):
        r = gate(value="999.99", confidence=0.99)
        assert not r.passed and r.failed_check == "number_in_quote"

    def test_page_that_was_never_shown(self, gate):
        r = gate(page=84, confidence=0.99)
        assert not r.passed and r.failed_check == "page_in_scope"

    def test_quote_from_a_page_that_does_not_hold_it(self, gate):
        r = gate(quote="Grey market premium stood at 495")
        assert not r.passed and r.failed_check == "quote_on_page"

    def test_a_printed_page_we_did_not_route_is_not_reread_as_a_pdf_index(self, gate):
        """Printed 334 and pdf 334 are both real pages here, nine apart.

        Printed 334 was not routed. Reading the citation as a pdf index
        instead -- which pdf 334 is, and which we did route -- would answer a
        correct citation with a different page and then blame the quote for
        not being on it. The miss belongs to the routing and is reported as
        one.
        """
        r = gate(page=334)
        assert not r.passed and r.failed_check == "page_in_scope"
        assert "not among the pages supplied" in r.reason

    def test_wrong_period(self, gate):
        r = gate(period="FY2024")
        assert not r.passed and r.failed_check == "period_matches"

    def test_missing_unit(self, gate):
        r = gate(unit=None)
        assert not r.passed

    def test_missing_quote(self, gate):
        r = gate(quote=None)
        assert not r.passed and r.failed_check == "contract"

    def test_honest_not_found_is_not_a_pass(self, gate):
        r = gate(found=False, value=None, quote=None, page=None,
                 not_found_reason="not on these pages")
        assert not r.passed and r.failed_check == "answered"

    def test_high_confidence_does_not_rescue_a_bad_citation(self, gate):
        """Confidence confers no authority."""
        r = gate(quote="Revenue grew strongly during the year", confidence=1.0)
        assert not r.passed


class TestAmbiguousRows:
    """A restated-financials row carries one column per period. Finding the
    number in the row does not prove it came from the right column, so the
    field is flagged for a reviewer rather than trusted silently."""

    def test_multi_period_row_is_flagged(self, gate):
        # the restated row reads "(177.37) 508.80 727.57 685.43" - four
        # periods on one line, of which only one is FY2026
        r = gate()
        assert r.passed, "the figure really is on the page"
        assert r.ambiguous_row
        assert "727.57" in r.candidate_numbers

    def test_an_advisory_does_not_fail_the_gate(self, gate):
        r = gate()
        assert r.passed and r.failed_check is None and r.advisories

    def test_an_advisory_does_not_mask_a_real_failure(self, gate):
        r = gate(period="FY2024")
        assert not r.passed and r.failed_check == "period_matches"

    def test_flag_is_reported(self, gate):
        d = gate().to_dict()
        assert d["ambiguous_row"] is True and d["advisories"]


class TestGateReport:
    def test_every_check_is_recorded(self, gate):
        r = gate()
        names = [c.name for c in r.checks]
        for expected in ("answered", "contract", "page_in_scope", "quote_on_page",
                         "number_in_quote", "unit_plausible", "unit_known",
                         "period_matches"):
            assert expected in names

    def test_it_stops_at_the_first_failure(self, gate):
        r = gate(page=84)
        assert not r.checks[-1].passed and r.checks[-1].name == "page_in_scope"

    def test_report_is_serialisable(self, gate):
        d = gate().to_dict()
        assert d["passed"] is True and d["canonical_unit"] == "INR_CRORE"


class TestSecondPass:
    def test_identical_readings_agree(self):
        assert second_pass_agrees("508.80", "508.8")[0]

    def test_different_readings_do_not(self):
        ok, why = second_pass_agrees("508.80", "520.10")
        assert not ok and "508.80" in why and "520.10" in why

    def test_a_missing_reading_is_not_agreement(self):
        assert not second_pass_agrees("508.80", None)[0]

    def test_text_fields_compare_literally(self):
        assert second_pass_agrees("Tonbo Imaging", "Tonbo Imaging")[0]
        assert not second_pass_agrees("Tonbo Imaging", "Tonbo Imaging Ltd")[0]
