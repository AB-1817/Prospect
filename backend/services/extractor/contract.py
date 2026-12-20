"""The contract an extraction must satisfy.

The model cannot return a bare number. It must say where it read the value
and quote the sentence it read. Anything outside this shape is rejected
before it reaches the rest of the system, so "the model computed it" and
"the model decided" are not expressible answers.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator


class Extraction(BaseModel):
    """One field, as the model reports it."""

    found: bool = Field(description="False if the value is not on the pages shown.")
    value: str | None = Field(
        default=None,
        description="The value exactly as printed, digits unchanged. Null if not found.",
    )
    unit: str | None = Field(
        default=None,
        description=(
            "One of INR_MILLION, INR_CRORE, INR_LAKH, INR, SHARES, PERCENT, "
            "TIMES, COUNT, or null for text."
        ),
    )
    period: str | None = Field(
        default=None, description="FY2024, FY2025, FY2026, Q1FY2027 or null."
    )
    page: int | None = Field(
        default=None, description="The PAGE number printed in the header of the extract."
    )
    quote: str | None = Field(
        default=None,
        description=(
            "The sentence or table row on that page containing the value, "
            "copied verbatim. Must contain the value."
        ),
    )
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    not_found_reason: str | None = Field(
        default=None, description="Why the value is absent. Required when found is false."
    )

    @field_validator("value", "quote", "unit", "period", "not_found_reason", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @property
    def is_answer(self) -> bool:
        return bool(self.found and self.value and self.quote and self.page)


#: The schema handed to the model. Kept narrow on purpose.
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "value": {"type": "string", "nullable": True},
        "unit": {
            "type": "string",
            "nullable": True,
            "enum": [
                "INR_MILLION", "INR_CRORE", "INR_LAKH", "INR",
                "SHARES", "PERCENT", "TIMES", "COUNT", "NONE",
            ],
        },
        "period": {"type": "string", "nullable": True},
        "page": {"type": "integer", "nullable": True},
        "quote": {"type": "string", "nullable": True},
        "confidence": {"type": "number"},
        "not_found_reason": {"type": "string", "nullable": True},
    },
    "required": ["found", "confidence"],
}


SYSTEM_RULES = """\
You read offer documents for a bank's investment team. You locate values. \
You do not analyse, compute, compare or recommend.

Rules, in order of importance:

1. Report only what is printed on the pages given to you. If the value is not \
there, set found to false and say why. Never estimate, never carry a number \
over from another period, never infer a figure from other figures.
2. The quote must be copied from the page, character for character, and must \
contain the value you report. A quote you have tidied up or reconstructed is \
a wrong answer.
3. The page number must be the one printed in the "PAGE n" header above the \
text you took the value from.
4. Report the value exactly as printed: do not convert units, do not rescale, \
do not round, do not strip or add digit grouping.
5. State the unit as printed on that page or in its table header. If the page \
does not say, set unit to null rather than assuming one.
6. For a table, the quote is the whole row, label and figure together. The \
value is only the figure itself. Never put a row, a column heading, a cell \
separator or a second figure into value.
7. A negative number printed in brackets, such as (177.40), is negative. \
Report it as -177.40.
8. Value carries the thing asked for and nothing attached to it on the page. \
A name is the name, without the address, telephone number, e-mail or the \
title printed beside it. Where the page runs several items together, copy \
them as the page joins them: if it prints "A and B", value is "A and B", not \
"A; B" and not "A, B". Joining, splitting or abbreviating what the page \
prints makes the quote stop matching, and the answer is then discarded.

Your answer is checked against the page by a program. A value whose quote \
cannot be found there is discarded, so a confident guess is worse to us than \
an honest "not found".
"""


# A period as the field catalogue names it ("FY2026") and a period as a
# prospectus prints it above a column ("March 31, 2026") are not the same
# string, and the difference is the single largest cause of a figure being
# read from the wrong column. An Indian restated table puts the most recent
# interim period leftmost, so a reader that reaches for the first column it
# sees, and matches on the year alone, takes the three-month stub every
# time. These functions spell out, for one requested period, which heading
# belongs to it and which neighbouring heading does not.

def _fy_window(year: int) -> tuple[str, str]:
    """The twelve months a named Indian financial year covers."""
    return (f"April 1, {year - 1}", f"March 31, {year}")


def period_guidance(period: str) -> list[str]:
    """Plain sentences naming the column a period is, and the ones it is not."""
    text = (period or "").strip().upper().replace(" ", "")
    full = re.fullmatch(r"FY(\d{4})", text)
    if full:
        year = int(full.group(1))
        start, end = _fy_window(year)
        return [
            f"{period} is the twelve months from {start} to {end}. The column "
            f"you want is the one headed with the year ended {end} - it may be "
            f'printed as "{end}", "Year ended {end}", "FY{year}" or just '
            f'"{year}".',
            f'A column headed "June 30, {year}", "September 30, {year}", '
            f'"December 31, {year}" or "three months ended" is an interim '
            f"period inside the NEXT financial year, not {period}. It carries "
            f"the same year number and is a different answer.",
            f'A column headed "March 31, {year - 1}" is FY{year - 1}, the '
            f"year before the one asked for.",
        ]
    quarter = re.fullmatch(r"Q([1-4])FY(\d{4})", text)
    if quarter:
        q, year = int(quarter.group(1)), int(quarter.group(2))
        ends = {1: f"June 30, {year - 1}", 2: f"September 30, {year - 1}",
                3: f"December 31, {year - 1}", 4: f"March 31, {year}"}
        months = {1: "three", 2: "six", 3: "nine", 4: "twelve"}
        return [
            f"{period} is the {months[q]} months ended {ends[q]}. The column "
            f'you want is headed "{ends[q]}" or "{months[q]} months ended '
            f'{ends[q]}".',
            f'A column headed "March 31, {year - 1}" is the full year FY'
            f"{year - 1} and is a different answer, even though it is the "
            f"nearest column.",
        ]
    return [f"The column heading must say {period}. A heading that merely "
            f"shares a year number with it is a different period."]


def build_prompt(spec, page_text: str) -> str:
    """The user half of the prompt for one field."""
    guidance = period_guidance(spec.period) if spec.period else []
    lines = [
        f"Field to locate: {spec.label}",
        f"What it is: {spec.hint}" if spec.hint else "",
        f"Expected unit: {spec.unit}" if spec.unit else "",
        f"Expected period: {spec.period}" if spec.period else "",
        *(f"  {line}" for line in guidance),
        "",
        "Pages from the document follow. Each begins with its printed page",
        "number. Cite that number. In a table, | separates the cells of a row;",
        "match each cell to the heading in the same position. A period heading",
        "may be split over several lines above the figures.",
        "The document may word the line differently from the field name.",
        "",
        page_text,
    ]
    if guidance:
        # Repeated below the pages on purpose. The pages are long, and the
        # column a figure sits under is decided after they have been read.
        lines += [
            "",
            f"Before you answer, name the column heading you are reading from "
            f"and check it against {spec.period}:",
            *(f"  {line}" for line in guidance),
            f"If no column on these pages is {spec.period}, set found to false "
            f"and say which periods you did see. A figure from a neighbouring "
            f"column is not a partial answer; it is a wrong one, and it will "
            f"be discarded.",
        ]
    return "\n".join(x for x in lines if x != "")
