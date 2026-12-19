"""Does the router put the right page in front of the model?

Coverage has three places to fail, and they need different work: the router
never shows the page, the model reads the page and misses the figure, or the
gate refuses what the model returns. A single accuracy number hides which
one is happening, and the first is the cheapest to fix and the easiest to
overlook.

This measures the router alone, with no model involved and no network: for
every annotated field, is the page the annotator used among the pages the
router would send, and how high in the ranking is it?

    Hit@k   the share of fields whose answer page is in the first k pages
    MRR     the mean of 1/rank over the same fields; 1.0 means the answer
            page was always ranked first

Pages are compared as the numbers printed on them, because that is what an
annotator writes down. The two differ by five in the Tonbo prospectus, and
comparing them directly would report a router that never works.

Run it with:

    python -m backend.services.extractor.routing_eval
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from backend.config import settings
from backend.services.extractor.annotations import GoldEntry, load_gold_set
from backend.services.extractor.field_catalogue import FieldSpec, load_catalogue
from backend.services.extractor.router import route_field
from backend.services.parser.pdf_parser import build_page_labels, load
from backend.services.parser.section_map import build_section_map

#: Reported at each of these depths. Six is what a field is actually shown.
DEPTHS = (1, 3, 6, 10)


@dataclass
class Placement:
    """Where the router put one field's answer page."""

    key: str
    document: str
    wanted_page: int
    rank: int | None          # 1-based; None when the page is not routed at all
    routed: list[int] = field(default_factory=list)

    @property
    def found(self) -> bool:
        return self.rank is not None

    def to_dict(self) -> dict:
        return {"key": self.key, "document": self.document,
                "wanted_page": self.wanted_page, "rank": self.rank,
                "routed": self.routed[:10]}


def rank_of(wanted: int, routed: list[int]) -> int | None:
    return routed.index(wanted) + 1 if wanted in routed else None


def place(entry: GoldEntry, spec: FieldSpec, doc, sections, labels,
          cache: dict) -> Placement:
    route = route_field(doc, spec, sections, cache)
    printed = [labels.get(p, p) for p in (route.ranked or route.pages)]
    return Placement(key=entry.key, document=Path(entry.document or "").name,
                     wanted_page=entry.page, routed=printed,
                     rank=rank_of(entry.page, printed))


def measure(placements: list[Placement]) -> dict:
    """Hit@k and MRR over the fields that have an annotated page."""
    scored = [p for p in placements if p.wanted_page]
    if not scored:
        return {"fields": 0, "note": "no annotated page to measure against"}
    hits = {f"hit@{k}": round(
        sum(1 for p in scored if p.rank and p.rank <= k) / len(scored), 3)
        for k in DEPTHS}
    mrr = sum(1 / p.rank for p in scored if p.rank) / len(scored)
    return {"fields": len(scored), **hits, "mrr": round(mrr, 3),
            "never_routed": sorted(p.key for p in scored if not p.found)}


def by_document(placements: list[Placement]) -> dict:
    """The same figures per document, so one bad layout cannot hide."""
    grouped: dict[str, list[Placement]] = defaultdict(list)
    for p in placements:
        grouped[p.document or "unknown"].append(p)
    return {name: measure(rows) for name, rows in sorted(grouped.items())}


def run(gold=None) -> dict:
    """Route every annotated field and report where its page landed."""
    gold = gold or load_gold_set()
    catalogue = load_catalogue()
    placements: list[Placement] = []
    parsed: dict[Path, tuple] = {}

    for entry in gold.asserted:
        spec = catalogue.by_key(entry.key)
        path = _source(entry)
        if spec is None or path is None or not entry.page:
            continue
        if path not in parsed:
            doc = load(str(path))
            parsed[path] = (doc, build_section_map(doc), build_page_labels(doc), {})
        doc, sections, labels, cache = parsed[path]
        placements.append(place(entry, spec, doc, sections, labels, cache))

    return {"overall": measure(placements),
            "by_document": by_document(placements),
            "placements": [p.to_dict() for p in placements]}


def _source(entry: GoldEntry) -> Path | None:
    """The file an annotation was taken from, if it is on this machine."""
    name = (entry.document or "").strip()
    if not name:
        return None
    found = sorted(Path(settings.sources_dir).rglob(name))
    return found[0] if found else None


def main() -> int:
    body = run()
    overall = body["overall"]
    if not overall.get("fields"):
        print("Nothing to measure: the annotated documents are not on this "
              "machine.")
        return 2
    print(f"router, {overall['fields']} annotated fields")
    for k in DEPTHS:
        print(f"  hit@{k:<3} {overall[f'hit@{k}']:.3f}")
    print(f"  MRR    {overall['mrr']:.3f}")
    if overall["never_routed"]:
        print(f"  never routed to the answer: {', '.join(overall['never_routed'])}")
    print()
    for name, rows in body["by_document"].items():
        if rows.get("fields"):
            print(f"  {name[:48]:50s} {rows['fields']:>3} fields  "
                  f"hit@6 {rows['hit@6']:.2f}  MRR {rows['mrr']:.2f}")
    out = settings.storage_dir / "evaluation" / "routing.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(body, indent=1), encoding="utf-8")
    print(f"\nwritten to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
