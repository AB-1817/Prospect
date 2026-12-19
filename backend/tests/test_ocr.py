"""Recognition, and the refusal that matters more than the recognition.

The engine itself is not the interesting part of this module. These tests are
mostly about one rule: a document classified above PUBLIC is never sent to an
engine that reads a page by uploading it. The governance rules for this case
forbid that outright, and the policy extract in the supplied package is both
confidential and a scan -- exactly the combination where a system that kept
the rule as a warning rather than as a refusal would break it.

A fake engine stands in for Tesseract throughout. That is deliberate: these
tests have to pass on a machine with no OCR engine installed, and what is
under test is the decision about where a page goes, not Tesseract's accuracy.
One test does render a real page of the real scanned advertisement, so the
rasterisation that recognition depends on is checked against a real file.
"""

from __future__ import annotations

import pytest

from backend.models.core import Confidentiality
from backend.services.parser import ocr

ADVERT = "data/sources/02_Public_Input_Data/TIIL_Price Band Ad_FE_12.10.2026.pdf"
POLICY = ("data/sources/03_Redacted_Internal_Data/"
          "Equity_Investments_IPO_Extract.pdf")


class FakeLocal:
    """An engine that reads on this machine, as Tesseract does."""

    name = "fake-local"
    local = True

    def __init__(self, text: str = "Price Band: Rs. 665 to Rs. 700 per share",
                 confidence: float = 0.91):
        self.text, self.confidence = text, confidence
        self.calls = 0

    def read(self, image_png: bytes) -> tuple[str, float]:
        assert image_png[:4] == b"\x89PNG", "the engine should be handed a PNG"
        self.calls += 1
        return self.text, self.confidence


class FakeRemote(FakeLocal):
    """An engine that reads a page by sending it somewhere else."""

    name = "fake-remote"
    local = False


class TestWhereAPageMayBeSent:
    def test_a_confidential_scan_is_refused_to_a_remote_engine(self):
        with pytest.raises(ocr.ClassificationRefused):
            ocr.recognise(POLICY, Confidentiality.CONFIDENTIAL,
                          engine=FakeRemote(), pages=[1])

    def test_the_refusal_names_the_engine_and_the_classification(self):
        with pytest.raises(ocr.ClassificationRefused) as caught:
            ocr.recognise(POLICY, Confidentiality.CONFIDENTIAL,
                          engine=FakeRemote(), pages=[1])
        assert caught.value.engine == "fake-remote"
        assert caught.value.classification == Confidentiality.CONFIDENTIAL

    def test_nothing_is_read_before_the_refusal(self):
        """The check has to come before the first page is handed over.

        A refusal raised after the pages were already uploaded would record
        the right complaint about an upload that had already happened.
        """
        engine = FakeRemote()
        with pytest.raises(ocr.ClassificationRefused):
            ocr.recognise(POLICY, Confidentiality.CONFIDENTIAL, engine=engine,
                          pages=[1, 2, 3])
        assert engine.calls == 0

    @pytest.mark.parametrize("classification", [
        Confidentiality.INTERNAL,
        Confidentiality.CONFIDENTIAL,
        Confidentiality.RESTRICTED,
    ])
    def test_every_classification_above_public_is_refused(self, classification):
        with pytest.raises(ocr.ClassificationRefused):
            ocr.recognise(ADVERT, classification, engine=FakeRemote(),
                          pages=[1])

    def test_a_public_scan_may_go_to_a_remote_engine(self):
        """The advertisements are public newspaper pages. Nothing is at risk."""
        result = ocr.recognise(ADVERT, Confidentiality.PUBLIC,
                               engine=FakeRemote(), pages=[1])
        assert result.pages[0].text

    def test_a_local_engine_reads_a_confidential_scan(self):
        """Local recognition is not an upload, so the rule does not bite."""
        result = ocr.recognise(POLICY, Confidentiality.CONFIDENTIAL,
                               engine=FakeLocal(), pages=[1])
        assert result.pages[0].text


class TestRecognition:
    def test_it_reads_the_pages_it_was_asked_for(self):
        result = ocr.recognise(ADVERT, Confidentiality.PUBLIC,
                               engine=FakeLocal(), pages=[1, 2])
        assert [p.number for p in result.pages] == [1, 2]

    def test_a_low_confidence_page_is_not_offered_to_the_extractor(self):
        """Fuzzy matching against noise would find quotes that are not there."""
        engine = FakeLocal(confidence=0.2)
        result = ocr.recognise(ADVERT, Confidentiality.PUBLIC, engine=engine,
                               pages=[1])
        assert result.pages[0].usable is False
        assert result.text_of(1) == ""

    def test_an_empty_page_is_not_usable_however_confident_the_engine(self):
        engine = FakeLocal(text="   \n  ", confidence=0.99)
        result = ocr.recognise(ADVERT, Confidentiality.PUBLIC, engine=engine,
                               pages=[1])
        assert result.pages[0].usable is False

    def test_it_records_which_engine_read_the_document(self, ):
        """Which engine read a page belongs in the audit record with it."""
        result = ocr.recognise(ADVERT, Confidentiality.PUBLIC,
                               engine=FakeLocal(), pages=[1])
        assert result.to_dict()["engine"] == "fake-local"
        assert result.to_dict()["mean_confidence"] == 0.91


class TestRendering:
    def test_a_real_scanned_page_renders_to_a_png(self):
        """Checked against the actual advertisement, not a fixture."""
        png = ocr.render(ADVERT, 1, dpi=72)
        assert png[:4] == b"\x89PNG"
        assert len(png) > 1000

    def test_a_page_outside_the_document_is_an_error(self):
        with pytest.raises(IndexError):
            ocr.render(ADVERT, 999)


class TestWhenNothingCanRead:
    def test_recognition_without_an_engine_says_what_to_install(self,
                                                                monkeypatch):
        monkeypatch.setattr(ocr, "available_engines", list)
        with pytest.raises(ocr.NoEngine) as caught:
            ocr.recognise(ADVERT, Confidentiality.PUBLIC, pages=[1])
        assert "Tesseract" in str(caught.value)

    def test_the_gap_is_explained_rather_than_reported_as_a_parse_failure(
            self, monkeypatch):
        """A reader of the exception report must see the real reason.

        "Parsing failed" would send someone looking for a bug in the parser
        when the truth is that no engine is installed.
        """
        monkeypatch.setattr(ocr, "available_engines", list)
        reason = ocr.why_unread(POLICY, Confidentiality.CONFIDENTIAL)
        assert "no OCR engine is installed" in reason

    def test_a_confidential_scan_with_only_a_remote_engine_says_so(
            self, monkeypatch):
        monkeypatch.setattr(ocr, "available_engines", lambda: [FakeRemote()])
        reason = ocr.why_unread(POLICY, Confidentiality.CONFIDENTIAL)
        assert "recognition was refused" in reason
        assert "confidential" in reason
