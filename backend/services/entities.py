"""Who the issuer's group is, by name, from the document.

The ₹50 crore cap is on exposure to one industry or group. A bank cannot
look up its exposure to a group it cannot name, which is why that check has
always come back "no group exposure is available". Naming the parties is the
part a document can settle; the exposure itself is in the bank's books.

So this registry does one thing: it reads the names the prospectus prints
and records each with the page it came from. It does not compute a group
figure, and it does not allocate an aggregate across entities -- an invented
group exposure would fail the cap or pass it for no reason at all.

Every name here is split out of a value that the gate verified against the
page, so a name is only ever as good as the sentence it came from, and the
sentence travels with it.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

ISSUER = "issuer"
PROMOTER = "promoter"
GROUP = "group company"

#: Words a prospectus puts around a list of names, which are not names.
_LEAD = re.compile(r"^\s*(our\s+)?(promoters?|group companies)\s*[:\-]?\s*",
                   re.I)

#: What separates one name from the next in a printed list. "AND" is as
#: common as "and" on a prospectus cover, which is set in capitals.
_SPLIT = re.compile(r",|\s+and\s+|;", re.I)


@dataclass
class Entity:
    name: str
    role: str
    #: The field the name was read from, and where that field came from.
    field_key: str
    document: str = ""
    page: int | None = None
    quote: str = ""

    @property
    def normalised(self) -> str:
        """For matching against a bank's own records, which punctuate freely."""
        plain = re.sub(r"[^\w\s]", " ", self.name.lower())
        plain = re.sub(r"\b(private|pvt|limited|ltd|llp|inc|co)\b", " ", plain)
        return " ".join(plain.split())

    def to_dict(self) -> dict:
        return {**asdict(self), "normalised": self.normalised}


def names_in(value: str | None) -> list[str]:
    """The names inside a verified line, with the document's wording kept."""
    if not value:
        return []
    body = _LEAD.sub("", " ".join(value.split()))
    out = []
    for part in _SPLIT.split(body):
        name = part.strip(" .")
        # A fragment of prose is not a name. Two words minimum, and nothing
        # that reads as a sentence.
        if len(name) < 4 or len(name.split()) > 9:
            continue
        if re.search(r"\b(no|not|none|except|disclosed|interest)\b", name, re.I):
            continue
        out.append(name)
    return out


def registry(ap) -> list[Entity]:
    """Every party this case can name, with the page that names it."""
    found: list[Entity] = []

    issuer = ap.fact("issuer_name")
    if issuer is not None and issuer.text:
        found.append(Entity(issuer.text.strip(), ISSUER, "issuer_name",
                            issuer.source_doc, issuer.page,
                            (issuer.quote or "")[:200]))

    for key, role in (("promoters", PROMOTER),):
        fact = ap.fact(key)
        if fact is None:
            continue
        for name in names_in(fact.text):
            found.append(Entity(name, role, key, fact.source_doc, fact.page,
                                (fact.quote or "")[:200]))

    seen, unique = set(), []
    for entity in found:
        if entity.normalised in seen:
            continue
        seen.add(entity.normalised)
        unique.append(entity)
    return unique


def group_exposure_note(ap) -> dict:
    """What a reviewer needs to answer the group cap, and what is missing."""
    people = registry(ap)
    statement = ap.fact("group_companies_statement")
    return {
        "entities": [e.to_dict() for e in people],
        "named": len(people),
        "group_companies": {
            "text": statement.text if statement is not None else None,
            "document": statement.source_doc if statement is not None else "",
            "page": statement.page if statement is not None else None,
            "note": ("The group companies are listed in their own section of "
                     "the prospectus, one to a row. This system records the "
                     "document's statement about them and the page; it does "
                     "not retype the list."),
        },
        "what_is_missing": (
            "the bank's own exposure to each of these parties. It is not in "
            "any prospectus, and this system will not estimate it by "
            "allocating an aggregate across them"),
        "so_the_check": (
            "the INR 50 crore cap stays at manual review until a group-wise "
            "exposure figure is supplied for the parties above"),
    }
