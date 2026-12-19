"""Page text with word coordinates.

Everything the verification gate does rests on this: we keep each page's
words with their boxes so a quoted sentence can be found again and shown.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import fitz


@dataclass
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    block: int
    line: int
    idx: int


@dataclass
class Page:
    number: int                 # 1-based, as a reader counts
    width: float
    height: float
    text: str
    words: list[Word] = field(default_factory=list)
    #: normalised stream + map back to word index, built lazily
    _norm: str | None = None
    _norm_map: list[int] = field(default_factory=list)

    #: Below this many usable characters a page carries no readable text.
    MIN_USABLE_CHARS = 40

    @property
    def is_scanned(self) -> bool:
        """True when nothing can be read from this page.

        Counting stripped characters is not enough. A PDF whose embedded font
        carries no usable character map -- which is how the price band
        advertisements in this package are built -- extracts as a run of
        control characters. Those are not whitespace, so a length test passes
        them as text, and a page of mojibake would then be sent to a model
        that could read a plausible-looking price band out of nothing.

        Two tests, and either one condemns the page: no word was extracted
        with coordinates, or what came out is mostly not printable. A page
        with no positioned words also cannot be cited, since there is nothing
        to draw a box around.
        """
        if not self.words:
            return True
        usable = sum(1 for ch in self.text if ch.isprintable() and not ch.isspace())
        return usable < self.MIN_USABLE_CHARS

    def normalised(self) -> tuple[str, list[int]]:
        """Lower-case, punctuation-free character stream plus, for each
        character, the index of the word it came from."""
        if self._norm is None:
            chars: list[str] = []
            owners: list[int] = []
            for w in self.words:
                token = normalise_text(w.text)
                if not token:
                    continue
                if chars:
                    chars.append(" ")
                    owners.append(w.idx)
                for ch in token:
                    chars.append(ch)
                    owners.append(w.idx)
            self._norm = "".join(chars)
            self._norm_map = owners
        return self._norm, self._norm_map


_PUNCT = re.compile(r"[^a-z0-9.%\-/ ]+")
_WS = re.compile(r"\s+")
# Indian digit grouping and thousands separators are noise for matching
_COMMA_IN_NUMBER = re.compile(r"(?<=\d),(?=\d)")


#: "(177.37)" -> "-177.37". Applied after digit grouping is stripped, and
#: only to a bracket that holds nothing but a number.
_BRACKETED_NUMBER = re.compile(r"\(\s*(\d+(?:\.\d+)?)\s*\)")


def normalise_text(s: str) -> str:
    """Fold a string to the stream the matcher works on.

    Hyphenation, line wrapping, curly quotes and digit grouping all differ
    between what a model quotes and what the PDF holds; none of them should
    make a true quote look false.
    """
    s = unicodedata.normalize("NFKD", s)
    s = s.replace("\u2019", "'").replace("\u2018", "'")
    s = s.replace("\u201c", '"').replace("\u201d", '"')
    s = s.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    s = s.replace("\u20b9", " inr ").replace("₹", " inr ")
    s = s.lower()
    s = _COMMA_IN_NUMBER.sub("", s)
    s = s.replace("-\n", "").replace("\n", " ")
    # A figure in brackets is a negative figure in every financial statement
    # in the package, and the extraction contract asks for it to be reported
    # with a minus sign. Folding the brackets away as punctuation erased that
    # sign before the number could be checked, so a loss correctly reported
    # as -177.37 could not be matched to the "(177.37)" it was read from.
    s = _BRACKETED_NUMBER.sub(r"-\1", s)
    s = _PUNCT.sub(" ", s)
    s = _WS.sub(" ", s)
    return s.strip()


class ParsedDocument:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._doc = fitz.open(self.path)
        self._pages: dict[int, Page] = {}
        self._checksum: str | None = None

    def __len__(self) -> int:
        return self._doc.page_count

    @property
    def page_count(self) -> int:
        return self._doc.page_count

    def page(self, number: int) -> Page:
        """1-based page access.

        A page the PDF has no text for falls back to recognised words, if
        this document has been through an OCR pass. The fallback returns the
        same `Page` with the same word boxes, so nothing downstream -- the
        router, the gate, the page viewer -- can tell the difference, and
        nothing downstream is relaxed because the text was recognised.
        """
        if number in self._pages:
            return self._pages[number]
        if number < 1 or number > self.page_count:
            raise IndexError(f"page {number} outside 1..{self.page_count}")
        p = self._doc[number - 1]
        words: list[Word] = []
        for i, w in enumerate(p.get_text("words")):
            x0, y0, x1, y1, text, block, line, _ = w
            words.append(Word(text, x0, y0, x1, y1, block, line, i))
        page = Page(
            number=number,
            width=p.rect.width,
            height=p.rect.height,
            text=p.get_text("text"),
            words=words,
        )
        if page.is_scanned:
            page = self._recognised(number) or page
        self._pages[number] = page
        return page

    def _recognised(self, number: int) -> Page | None:
        """The page as an earlier OCR pass read it, if it read it at all."""
        from backend.services.parser import ocr

        payload = ocr.cached_page(self.checksum, number)
        if not payload or not payload.get("words"):
            return None
        words = [
            Word(w["text"], w["x0"], w["y0"], w["x1"], w["y1"], 0, 0, i)
            for i, w in enumerate(payload["words"])
        ]
        return Page(number=number, width=payload["width"],
                    height=payload["height"], text=payload["text"],
                    words=words)

    @property
    def checksum(self) -> str:
        """The file's SHA-256. The OCR cache is keyed on it, not on the name."""
        if self._checksum is None:
            self._checksum = sha256_file(self.path)
        return self._checksum

    def pages(self, start: int = 1, end: int | None = None):
        end = end or self.page_count
        for n in range(max(1, start), min(end, self.page_count) + 1):
            yield self.page(n)

    def text_of(self, start: int, end: int) -> str:
        """Readable text of a page range, each page headed by its number so a
        model that quotes from it can cite the right page."""
        out = []
        for page in self.pages(start, end):
            out.append(f"\n===== PAGE {page.number} =====\n{page.text}")
        return "".join(out)

    def render_page(self, number: int, dpi: int = 110) -> bytes:
        p = self._doc[number - 1]
        pix = p.get_pixmap(dpi=dpi)
        return pix.tobytes("png")

    def scanned_ratio(self, sample: int = 25) -> float:
        step = max(1, self.page_count // sample)
        checked = [self.page(n) for n in range(1, self.page_count + 1, step)]
        if not checked:
            return 0.0
        return sum(1 for p in checked if p.is_scanned) / len(checked)

    def close(self) -> None:
        self._doc.close()


def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


@lru_cache(maxsize=16)
def load(path: str) -> ParsedDocument:
    """Parsed documents are reused across requests; the RHP is 554 pages."""
    return ParsedDocument(path)


_PAGE_LABEL = re.compile(r"^\s*(\d{1,4})\s*$")


def _label_candidates(page: Page) -> list[int]:
    """A printed page number sits alone on the first or last non-empty line."""
    lines = [ln.strip() for ln in page.text.split("\n") if ln.strip()]
    out = []
    for ln in (lines[:1] + lines[-1:]) if lines else []:
        m = _PAGE_LABEL.match(ln)
        if m:
            n = int(m.group(1))
            if 0 < n < 10000:
                out.append(n)
    return out


def build_page_labels(doc: ParsedDocument) -> dict[int, int]:
    """Map PDF index -> printed page number.

    An RHP's front matter is unnumbered, so the printed number trails the PDF
    index by a constant. We read the labels we can see, take the dominant
    offset, and carry it across pages that print no number at all. Citations
    must name the page a reader turns to, not our array index.
    """
    offsets: dict[int, int] = {}
    seen: dict[int, int] = {}
    for page in doc.pages():
        for label in _label_candidates(page):
            off = page.number - label
            if 0 <= off <= 40:
                offsets[off] = offsets.get(off, 0) + 1
                seen[page.number] = label
                break
    if not offsets:
        return {n: n for n in range(1, doc.page_count + 1)}
    dominant = max(offsets, key=offsets.get)
    return {
        n: seen.get(n, n - dominant) if seen.get(n, n - dominant) > 0 else n
        for n in range(1, doc.page_count + 1)
    }


def invert_labels(labels: dict[int, int]) -> dict[int, int]:
    """Printed page -> PDF index. First occurrence wins."""
    out: dict[int, int] = {}
    for pdf_idx, printed in labels.items():
        out.setdefault(printed, pdf_idx)
    return out
