"""Optical character recognition, and the rule about where a page may be sent.

Three documents in the supplied package carry no extractable text at all: the
two price band advertisements, which are scans of newspaper pages, and the
thirteen-page investment policy extract, which is a scan of a printed
internal document. Without recognition they are registered, checksummed and
audited, and then read by nobody.

The reason this module is more than a wrapper around an OCR engine is the
second of those. **Recognition decides where a page is sent.** A local engine
reads the page on this machine. A vision model reads it by uploading an image
of it to somebody else's server, and the policy extract is classified
confidential, which makes that upload the one thing the governance rules for
this case forbid outright:

    "Do not upload confidential or restricted information to an unapproved
    public AI service, repository or collaboration platform."

So an engine declares whether it is local, and a remote engine is refused for
any document above PUBLIC. The refusal is not a warning that can be clicked
past and not a setting that can be flipped: `recognise` raises, and the
document is recorded as unread with the reason. A scan nobody could read is a
gap in the appraisal, which the exception report states. A scan read by
sending it somewhere it should not go is a breach, which no output could
undo.

What recognition does *not* do is lower the bar. OCR text joins the ordinary
page text and faces the same verification gate: the quoted sentence must be
found on the page and the figure must be inside the quote. Recognised text
is noisier than typeset text, so more readings will be refused from these
documents than from the prospectus. That is the correct outcome. A gate that
relaxed for a blurry scan would be no gate.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Protocol

from backend.models.core import Confidentiality

#: Rendering resolution. 300 dpi is the floor at which Tesseract reads 8-point
#: newspaper body text reliably; below it, digits in a price table start to be
#: confused for one another, which is the one error class this system must not
#: introduce quietly.
DPI = 300

#: Below this, a page's recognition is reported but not offered to the
#: extractor. A page the engine itself has little faith in would otherwise
#: become a quote the gate matches fuzzily against noise.
MIN_PAGE_CONFIDENCE = 0.55


class NoEngine(RuntimeError):
    """No recognition engine is installed, so a scan cannot be read."""


class ClassificationRefused(RuntimeError):
    """A remote engine was asked to read a document it may not be sent.

    Raised, not logged. The caller cannot proceed without handling it, which
    is the point: there is no code path in which a confidential page is
    uploaded because a return value went unchecked.
    """

    def __init__(self, engine: str, classification: Confidentiality):
        super().__init__(
            f"{engine} reads a page by sending an image of it to a remote "
            f"service, and this document is classified "
            f"{classification.value}. Recognition is refused. Install a local "
            f"engine to read it, or leave it unread and let the exception "
            f"report state the gap."
        )
        self.engine = engine
        self.classification = classification


class Engine(Protocol):
    """What recognition needs from an engine, and nothing more."""

    name: str
    #: True when the page never leaves this machine.
    local: bool

    def read(self, image_png: bytes) -> tuple[str, float]:
        """Return the page's text and the engine's confidence in it, 0 to 1."""

    def read_words(self, image_png: bytes) -> list[OcrWord]:
        """The same page as positioned words.

        Text alone would be enough to find a quote, and not enough to show
        one. Every other page in this system can draw a box around the
        sentence a figure came from; a recognised page that could not would
        be the one place in the appraisal where a reader is asked to take a
        citation on trust. So the engine is required to give back positions,
        in pixels of the image it was handed.
        """


@dataclass(frozen=True)
class OcrWord:
    """One recognised word, in pixels of the rendered image."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    confidence: float


@dataclass
class RecognisedPage:
    number: int
    text: str
    confidence: float
    engine: str

    @property
    def usable(self) -> bool:
        return bool(self.text.strip()) and self.confidence >= MIN_PAGE_CONFIDENCE

    def to_dict(self) -> dict:
        return {"page": self.number, "characters": len(self.text),
                "confidence": round(self.confidence, 3), "engine": self.engine,
                "usable": self.usable}


@dataclass
class Recognition:
    path: str
    engine: str
    pages: list[RecognisedPage] = dc_field(default_factory=list)

    def page(self, number: int) -> RecognisedPage | None:
        return next((p for p in self.pages if p.number == number), None)

    def text_of(self, number: int) -> str:
        page = self.page(number)
        return page.text if page and page.usable else ""

    @property
    def usable_pages(self) -> list[RecognisedPage]:
        return [p for p in self.pages if p.usable]

    def to_dict(self) -> dict:
        return {
            "path": self.path, "engine": self.engine,
            "pages_read": len(self.pages),
            "pages_usable": len(self.usable_pages),
            "mean_confidence": (
                round(sum(p.confidence for p in self.pages) / len(self.pages), 3)
                if self.pages else None),
            "detail": [p.to_dict() for p in self.pages],
        }


# ----------------------------------------------------------------- engines

class TesseractEngine:
    """Local recognition. A page read by this engine does not leave the machine."""

    name = "tesseract"
    local = True

    def __init__(self, language: str = "eng", binary: str | None = None):
        self.language = language
        self.binary = binary or shutil.which("tesseract")

    @property
    def available(self) -> bool:
        if not self.binary:
            return False
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            return False
        return True

    def read(self, image_png: bytes) -> tuple[str, float]:
        import io

        import pytesseract
        from PIL import Image

        pytesseract.pytesseract.tesseract_cmd = self.binary
        image = Image.open(io.BytesIO(image_png))
        text = pytesseract.image_to_string(image, lang=self.language)
        # Tesseract reports a per-word confidence on a 0-100 scale and -1 for
        # anything it did not treat as a word. Averaging the real ones is a
        # fair reading of how much of the page it is sure of.
        data = pytesseract.image_to_data(
            image, lang=self.language, output_type=pytesseract.Output.DICT)
        scores = [int(c) for c in data.get("conf", []) if str(c).lstrip("-").isdigit()
                  and int(c) >= 0]
        confidence = (sum(scores) / len(scores) / 100) if scores else 0.0
        return text, confidence

    def read_words(self, image_png: bytes) -> list[OcrWord]:
        import io

        import pytesseract
        from PIL import Image

        pytesseract.pytesseract.tesseract_cmd = self.binary
        image = Image.open(io.BytesIO(image_png))
        data = pytesseract.image_to_data(
            image, lang=self.language, output_type=pytesseract.Output.DICT)
        words: list[OcrWord] = []
        for i, text in enumerate(data.get("text", [])):
            text = (text or "").strip()
            if not text:
                continue
            raw = str(data["conf"][i])
            score = int(raw) if raw.lstrip("-").isdigit() else -1
            if score < 0:
                continue
            x, y = float(data["left"][i]), float(data["top"][i])
            w, h = float(data["width"][i]), float(data["height"][i])
            words.append(OcrWord(text, x, y, x + w, y + h, score / 100))
        return words


def available_engines() -> list[Engine]:
    """Every engine that could run here, local ones first."""
    found: list[Engine] = []
    tesseract = TesseractEngine()
    if tesseract.available:
        found.append(tesseract)
    return found


# ------------------------------------------------------------- recognition

def render(path: str | Path, number: int, dpi: int = DPI) -> bytes:
    """One page as a PNG. Used for recognition, and for the exception report."""
    import fitz

    with fitz.open(path) as doc:
        if number < 1 or number > doc.page_count:
            raise IndexError(f"page {number} outside 1..{doc.page_count}")
        pixmap = doc[number - 1].get_pixmap(dpi=dpi)
        return pixmap.tobytes("png")


def recognise(path: str | Path, classification: Confidentiality,
              *, engine: Engine | None = None, pages: list[int] | None = None,
              dpi: int = DPI) -> Recognition:
    """Read a scanned document, refusing to send it where it may not go.

    `classification` is required rather than optional. An engine cannot
    decide for itself whether it is allowed to see a page, and a signature
    that let the caller omit the classification would make the unsafe call
    the shorter one to write.
    """
    import fitz

    engine = engine or next(iter(available_engines()), None)
    if engine is None:
        raise NoEngine(
            "No OCR engine is installed. Tesseract is the local engine this "
            "system expects: install it and ensure `tesseract` is on PATH. "
            "Until then a scanned document is registered and audited but not "
            "read, and the exception report states the gap."
        )
    if not engine.local and classification != Confidentiality.PUBLIC:
        raise ClassificationRefused(engine.name, classification)

    with fitz.open(path) as doc:
        wanted = pages or list(range(1, doc.page_count + 1))

    result = Recognition(path=str(path), engine=engine.name)
    for number in wanted:
        text, confidence = engine.read(render(path, number, dpi))
        result.pages.append(RecognisedPage(
            number=number, text=text, confidence=confidence,
            engine=engine.name))
    return result


def why_unread(path: str | Path, classification: Confidentiality) -> str:
    """One sentence for the exception report, when a scan cannot be read.

    Written here rather than at the call site so that the reason a document
    went unread is always the real one, and never a generic "parsing failed"
    that sends a reader looking in the wrong place.
    """
    engines = available_engines()
    if not engines:
        return ("This document carries no extractable text and no OCR engine "
                "is installed, so nothing was read from it. Install Tesseract "
                "to read it locally.")
    if classification != Confidentiality.PUBLIC and not any(
            e.local for e in engines):
        return (f"This document carries no extractable text, and the only "
                f"available engine would have to send an image of each page to "
                f"a remote service. The document is classified "
                f"{classification.value}, so recognition was refused.")
    return ("This document carries no extractable text. Recognition is "
            "available and has not been run for this document yet.")


# ------------------------------------------------------------------- cache
#
# A newspaper page takes Tesseract about forty seconds. Twenty-five scanned
# pages is a quarter of an hour, which is fine once and impossible inside a
# web request, so recognition is an offline pass whose result is stored and
# the parser reads the store.
#
# The cache is keyed on the file's SHA-256, not its name. A document that is
# replaced with a different file of the same name gets a different key and is
# recognised again, rather than being served somebody else's words.

CACHE_VERSION = 1


def has_words(checksum: str) -> bool:
    """Has recognition already been run on this file?"""
    try:
        body = cached(checksum)
    except OSError:
        return False
    return bool(body and body.get("pages"))


def cache_dir() -> Path:
    from backend.config import settings

    path = Path(settings.storage_dir) / "ocr"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_file(checksum: str) -> Path:
    return cache_dir() / f"{checksum}.json"


def store(checksum: str, path: str | Path, pages: dict[int, dict],
          *, engine: str, dpi: int) -> Path:
    """Write a document's recognised pages, merging with whatever is there."""
    import json

    target = cache_file(checksum)
    body = {"version": CACHE_VERSION, "checksum": checksum, "source": str(path),
            "engine": engine, "dpi": dpi, "pages": {}}
    if target.exists():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
            if existing.get("version") == CACHE_VERSION:
                body["pages"] = existing.get("pages", {})
        except (OSError, json.JSONDecodeError):
            pass
    for number, payload in pages.items():
        body["pages"][str(number)] = payload
    target.write_text(json.dumps(body), encoding="utf-8")
    return target


def cached(checksum: str) -> dict | None:
    """A document's recognised pages, or None when it has not been read."""
    import json

    target = cache_file(checksum)
    if not target.exists():
        return None
    try:
        body = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return body if body.get("version") == CACHE_VERSION else None


def cached_page(checksum: str, number: int) -> dict | None:
    body = cached(checksum)
    if body is None:
        return None
    return body.get("pages", {}).get(str(number))


def read_page(path: str | Path, number: int, classification: Confidentiality,
              *, engine: Engine | None = None, dpi: int = DPI) -> dict:
    """Recognise one page as positioned words, in PDF points.

    Tesseract works in pixels of the image it was handed; everything else in
    this system works in PDF points, because that is what the page viewer
    draws in and what the native parser reports. Converting here rather than
    at the point of use means a recognised page and a typeset one are the
    same kind of thing from here on, and the verification gate cannot tell
    them apart -- which is the whole intent.
    """
    import fitz

    engine = engine or next(iter(available_engines()), None)
    if engine is None:
        raise NoEngine(
            "No OCR engine is installed. Tesseract is the local engine this "
            "system expects: install it and ensure `tesseract` is on PATH.")
    if not engine.local and classification != Confidentiality.PUBLIC:
        raise ClassificationRefused(engine.name, classification)

    with fitz.open(path) as doc:
        rect = doc[number - 1].rect
        width, height = rect.width, rect.height

    image = render(path, number, dpi)
    scale = 72.0 / dpi
    words = [
        {"text": w.text, "x0": w.x0 * scale, "y0": w.y0 * scale,
         "x1": w.x1 * scale, "y1": w.y1 * scale, "conf": w.confidence}
        for w in engine.read_words(image)
    ]
    confidence = (sum(w["conf"] for w in words) / len(words)) if words else 0.0
    return {
        "number": number, "width": width, "height": height,
        "engine": engine.name, "dpi": dpi,
        "confidence": round(confidence, 4),
        "text": _lay_out(words),
        "words": words,
    }


def _lay_out(words: list[dict], line_tolerance: float = 4.0) -> str:
    """Reassemble positioned words into lines of text.

    Tesseract's own plain-text output is discarded in favour of this, so that
    the page's text and its words are two views of one thing. If they were
    produced separately, a quote could match the text and then fail to find a
    box -- the citation would be right and unshowable.
    """
    if not words:
        return ""
    ordered = sorted(words, key=lambda w: (round(w["y0"] / line_tolerance), w["x0"]))
    lines: list[list[dict]] = []
    for word in ordered:
        if lines and abs(word["y0"] - lines[-1][0]["y0"]) <= line_tolerance:
            lines[-1].append(word)
        else:
            lines.append([word])
    return "\n".join(
        " ".join(w["text"] for w in sorted(line, key=lambda w: w["x0"]))
        for line in lines
    )
