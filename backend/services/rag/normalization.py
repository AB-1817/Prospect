"""Text normalisation, and the chunk record every later stage works on.

Normalisation here is for *matching*, never for storage: the chunk keeps the
page's own words so a citation can be checked against the page, and the
normalised form is a separate field used for scoring. A system that stored
only its own tidied text could not prove anything about the document.

Indian offer documents need a specific, small set of foldings: the rupee sign
appears as a sign, as "Rs.", as "INR" and -- in a page Tesseract recognised --
as stray punctuation; lakh and crore appear beside million; and figures are
grouped both the Indian way (12,34,567) and the international way (1,234,567).
Folding those is the difference between a reader finding "restated PAT" and
not.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field

#: Punctuation and currency marks folded to a space before tokenising. The
#: rupee sign is here with the mojibake Tesseract leaves in its place: the
#: English training data has no glyph for it and renders it differently in
#: each newspaper, so neither form may decide whether a word matches.
_FOLD = {
    "\u20b9": " ", "\u00a0": " ", "\u2019": "'", "\u2018": "'",
    "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u2212": "-",
}

#: Expanded before tokenising so a question and a page meet on one spelling.
#: Only expansions that are unambiguous in an offer document belong here.
SYNONYMS: dict[str, str] = {
    "rhp": "red herring prospectus",
    "drhp": "draft red herring prospectus",
    "pat": "profit after tax",
    "ebitda": "earnings before interest tax depreciation amortisation",
    "eps": "earnings per share",
    "ronw": "return on net worth",
    "nav": "net asset value",
    "qib": "qualified institutional buyer",
    "qibs": "qualified institutional buyers",
    "nii": "non institutional investor",
    "rii": "retail individual investor",
    "ofs": "offer for sale",
    "brlm": "book running lead manager",
    "rta": "registrar and transfer agent",
    "rpt": "related party transaction",
    "md&a": "management discussion and analysis",
    "aum": "assets under management",
    "gnpa": "gross non performing assets",
    "nnpa": "net non performing assets",
    "cin": "corporate identity number",
    "roc": "registrar of companies",
    "sebi": "securities and exchange board of india",
    "icdr": "issue of capital and disclosure requirements",
    "nse": "national stock exchange",
    "bse": "bombay stock exchange",
}

_SCALES = {
    "lakhs": "lakh", "lacs": "lakh", "lac": "lakh",
    "crores": "crore", "crs": "crore", "cr": "crore",
    "millions": "million", "mn": "million", "mln": "million",
    "billions": "billion", "bn": "billion",
    "rs": "inr", "rs.": "inr", "inr": "inr", "rupees": "inr",
}

_WORD = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")


def fold(text: str) -> str:
    """Lower-case, fold punctuation and currency marks, collapse spaces."""
    text = unicodedata.normalize("NFKC", text or "")
    for bad, good in _FOLD.items():
        text = text.replace(bad, good)
    return re.sub(r"\s+", " ", text).strip().lower()


def tokens(text: str) -> list[str]:
    """Scoring tokens: folded, scale-normalised, acronyms expanded.

    Digit grouping is stripped so that 12,34,567 and 1,234,567 and 1234567 are
    one token. An offer document uses all three for the same figure, and a
    reader asking about "12,34,567 shares" must reach the page that prints it
    the other way.
    """
    folded = fold(text)
    folded = re.sub(r"(?<=\d),(?=\d)", "", folded)
    out: list[str] = []
    for raw in _WORD.findall(folded):
        word = _SCALES.get(raw, raw)
        expansion = SYNONYMS.get(word)
        if expansion:
            out.extend(_WORD.findall(expansion))
            out.append(word)
        else:
            out.append(word)
    return out


def looks_like_a_table(text: str) -> bool:
    """Does this page hold a table?

    Judged on the shape of the lines rather than on any library's opinion: a
    run of lines each carrying several figures or column separators is a
    table, and that is true of a typeset page and a recognised one alike.
    """
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) < 4:
        return False
    def numeric(line: str) -> bool:
        figures = len(re.findall(r"\(?-?\d[\d,]*(?:\.\d+)?\)?", line))
        return figures >= 3 or line.count("|") >= 2
    dense = sum(1 for ln in lines if numeric(ln))
    return dense >= 3 and dense / len(lines) >= 0.3


@dataclass
class Chunk:
    """One passage, with everything a citation and a filter need.

    The metadata is not decoration: `case_id`, `confidentiality` and
    `published_on` are applied as filters *before* retrieval scores anything,
    which is the only way a confidential page or another issuer's document can
    be prevented from reaching a reader who may not see it.
    """

    chunk_id: str
    case_id: str
    document_id: int
    doc_id: str
    file_name: str
    doc_type: str
    confidentiality: str
    checksum: str
    #: The page's own words, unmodified. What a citation is checked against.
    text: str
    pdf_page: int
    printed_page: int
    kind: str = "narrative"            # narrative | table | table_header
    section_title: str = ""
    section_path: str = ""
    parent_id: str | None = None
    table_id: str | None = None
    row_label: str = ""
    version_label: str | None = None
    published_on: str | None = None
    is_scanned: bool = False
    ocr_confidence: float | None = None
    chunking_version: str = ""
    embedding_model: str | None = None
    #: Set at index time from `text`; kept so scoring never re-tokenises.
    token_count: int = 0
    _tokens: list[str] = field(default_factory=list, repr=False)

    @property
    def scoring_tokens(self) -> list[str]:
        if not self._tokens:
            self._tokens = tokens(self.text)
            self.token_count = len(self._tokens)
        return self._tokens

    def citation(self) -> dict:
        """What the UI needs to open the page and highlight the excerpt."""
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "doc_id": self.doc_id,
            "file_name": self.file_name,
            "doc_type": self.doc_type,
            "version_label": self.version_label,
            "page": self.printed_page,
            "pdf_page": self.pdf_page,
            "section": self.section_title,
            "table_id": self.table_id,
            "row_label": self.row_label,
            "confidentiality": self.confidentiality,
            "is_scanned": self.is_scanned,
            "ocr_confidence": self.ocr_confidence,
        }

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("_tokens", None)
        return d
