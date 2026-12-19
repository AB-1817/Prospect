"""The contract an extraction must satisfy.

The model cannot return a bare number. It must say where it read the value
and quote the sentence it read. Anything outside this shape is rejected
before it reaches the rest of the system, so "the model computed it" and
"the model decided" are not expressible answers.
"""

from __future__ import annotations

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
6. For a table, quote the whole row: the label and the figure together.
7. A negative number printed in brackets, such as (177.40), is negative. \
Report it as -177.40.

Your answer is checked against the page by a program. A value whose quote \
cannot be found there is discarded, so a confident guess is worse to us than \
an honest "not found".
"""


def build_prompt(spec, page_text: str) -> str:
    """The user half of the prompt for one field."""
    lines = [
        f"Field to locate: {spec.label}",
        f"What it is: {spec.hint}" if spec.hint else "",
        f"Expected unit: {spec.unit}" if spec.unit else "",
        f"Expected period: {spec.period}" if spec.period else "",
        "",
        "Pages from the document follow. Each begins with its printed page",
        "number. Cite that number. In a table, | separates the cells of a row;",
        "match each cell to the heading in the same position. A period heading",
        "may be split over several lines above the figures.",
        "The document may word the line differently from the field name.",
        "",
        page_text,
    ]
    return "\n".join(x for x in lines if x != "")
