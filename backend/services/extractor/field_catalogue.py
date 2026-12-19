"""Load the field catalogue and work out which pages each field lives on."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field as dc_field
from functools import lru_cache
from pathlib import Path

import yaml

from backend.config import BASE_DIR
from backend.services.parser.section_map import Section, pages_for

CATALOGUE_PATH = BASE_DIR / "backend" / "data" / "field_catalogue.yaml"


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    group: str
    type: str
    criticality: str
    source: str
    hint: str
    unit: str | None = None
    period: str | None = None
    sections: tuple[str, ...] = ()
    locate: tuple[str, ...] = ()
    second_pass: bool = False
    #: Further document tiers this field may also be read from.
    #:
    #: `source` is where the field is authoritatively stated. A tier listed
    #: here is a second, independent statement of the same thing: the price
    #: band appears in the exchange filing and again in the price band
    #: advertisements, and reading both is how the system can tell that two
    #: sources agree rather than assuming it.
    #:
    #: Agreement is not asserted, it is observed. Two readings of one field
    #: from two documents go to the conflict scanner like any other pair; if
    #: they differ the field is withheld until a person chooses. A
    #: corroborating source can therefore only ever confirm the reading or
    #: stop it, never quietly override it -- `source` still decides which
    #: value wins when the hierarchy is consulted.
    corroborate: tuple[str, ...] = ()
    #: Phrases that name this line item. The row or column heading of the
    #: figure must carry one of them, and none of `row_excludes`.
    row_terms: tuple[str, ...] = ()
    row_excludes: tuple[str, ...] = ()
    #: "low" or "high" for a field printed as one end of a range.
    range_end: str | None = None

    @property
    def is_critical(self) -> bool:
        return self.criticality == "critical"

    @property
    def is_numeric(self) -> bool:
        return self.type == "number"

    def sought_in(self, doc_type: str) -> bool:
        """Is this field read from documents of that tier?"""
        return doc_type == self.source or doc_type in self.corroborate


@dataclass
class Catalogue:
    version: str
    frozen_on: str
    groups: dict[str, str]
    specs: list[FieldSpec] = dc_field(default_factory=list)
    digest: str = ""

    def by_key(self, key: str) -> FieldSpec | None:
        return next((s for s in self.specs if s.key == key), None)

    def for_source(self, source: str) -> list[FieldSpec]:
        return [s for s in self.specs if s.source == source]

    def __iter__(self):
        return iter(self.specs)

    def __len__(self) -> int:
        return len(self.specs)


@lru_cache(maxsize=1)
def load_catalogue(path: str | Path = CATALOGUE_PATH) -> Catalogue:
    raw_bytes = Path(path).read_bytes()
    raw = yaml.safe_load(raw_bytes.decode("utf-8"))
    specs = [
        FieldSpec(
            key=f["key"],
            label=f["label"],
            group=f["group"],
            type=f.get("type", "text"),
            criticality=f.get("criticality", "non_critical"),
            source=f.get("source", "rhp"),
            hint=(f.get("hint") or "").strip(),
            unit=f.get("unit"),
            period=f.get("period"),
            sections=tuple(f.get("sections") or ()),
            locate=tuple(f.get("locate") or ()),
            second_pass=bool(f.get("second_pass")),
            corroborate=tuple(f.get("corroborate") or ()),
            row_terms=tuple(f.get("row_terms") or ()),
            row_excludes=tuple(f.get("row_excludes") or ()),
            range_end=f.get("range_end"),
        )
        for f in raw["fields"]
    ]
    return Catalogue(
        version=raw["version"],
        frozen_on=raw.get("frozen_on", ""),
        groups=raw.get("groups", {}),
        specs=specs,
        digest=hashlib.sha256(raw_bytes).hexdigest()[:16],
    )


#: Pages sent for one field. Small on purpose: a short prompt is an accurate one.
MAX_PAGES_PER_FIELD = 10


def route(spec: FieldSpec, sections: list[Section], page_count: int) -> list[int]:
    """PDF pages a field may be read from.

    Routing, not retrieval. The model is shown the handful of pages that can
    hold the answer; it never sees the whole document, so it cannot pull a
    lookalike figure from an unrelated table two hundred pages away.
    """
    pages: list[int] = []
    for needle in spec.sections:
        for p in pages_for(sections, needle, limit=MAX_PAGES_PER_FIELD):
            if p not in pages:
                pages.append(p)
        if len(pages) >= MAX_PAGES_PER_FIELD:
            break
    if not pages:
        # no section matched: fall back to the front of the document, which
        # carries the offer summary, rather than guessing at the middle
        pages = list(range(1, min(MAX_PAGES_PER_FIELD, page_count) + 1))
    return pages[:MAX_PAGES_PER_FIELD]
