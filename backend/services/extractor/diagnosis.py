"""Where a reading was lost.

"Coverage is 61%" is not an engineering instruction. "Four fields were never
shown the page that holds the answer, three were refused because the model
quoted a sentence that is not on the page, and three because the column
heading could not be resolved" is: each sends you somewhere different.

Every miss is labelled with the stage that lost it, from the gate's own
record rather than from a guess:

    ROUTER_MISS       the pages sent to the model did not hold the answer
    EXTRACTION_MISS   the right page was shown and the model found nothing
    CITATION_MISS     the sentence quoted is not on the page, or the figure
                      is not inside the sentence
    PERIOD_MISMATCH   the figure sits in another period's column
    CELL_PROOF_MISS   the row or the column could not be established
    UNIT_MISS         the unit does not agree with the page
    CONTRADICTION     two independent readings disagreed
    NOT_RUN           the model could not be reached at all

A stage is reported for successes too, so a run can be read as "of the
fields that reached the gate, how many cleared it".
"""

from __future__ import annotations

ROUTER_MISS = "ROUTER_MISS"
EXTRACTION_MISS = "EXTRACTION_MISS"
CITATION_MISS = "CITATION_MISS"
PERIOD_MISMATCH = "PERIOD_MISMATCH"
CELL_PROOF_MISS = "CELL_PROOF_MISS"
UNIT_MISS = "UNIT_MISS"
CONTRADICTION = "CONTRADICTION"
NOT_RUN = "NOT_RUN"
PASSED = "PASSED"

#: Which stage each failed check belongs to. The gate records the first
#: check that failed, so this is a lookup rather than an inference.
BY_CHECK = {
    "answered": EXTRACTION_MISS,
    "contract": EXTRACTION_MISS,
    "page_in_scope": CITATION_MISS,
    "quote_on_page": CITATION_MISS,
    "number_in_quote": CITATION_MISS,
    "text_in_quote": CITATION_MISS,
    "range_end": CITATION_MISS,
    "unit_plausible": UNIT_MISS,
    "unit_known": UNIT_MISS,
    "cell_unit": UNIT_MISS,
    "period_matches": PERIOD_MISMATCH,
    "cell_period": PERIOD_MISMATCH,
    "cell_row": CELL_PROOF_MISS,
    "cell_column": CELL_PROOF_MISS,
    "cell_sign": CELL_PROOF_MISS,
    "cell_unproven": CELL_PROOF_MISS,
}

#: What to do about each, in the words of someone who has to fix it.
ADVICE = {
    ROUTER_MISS: "the page holding the answer was never shown to the model; "
                 "look at the section map and the field's keywords",
    EXTRACTION_MISS: "the right page was shown and nothing was found; look at "
                     "the prompt and the field's wording in the catalogue",
    CITATION_MISS: "the model quoted something the page does not say; the "
                   "reading is unsupported and refusing it is correct",
    PERIOD_MISMATCH: "the figure belongs to another period's column; refusing "
                     "it is the point of the cell proof",
    CELL_PROOF_MISS: "the page's own row or column headings could not be "
                     "resolved; look at table reconstruction",
    UNIT_MISS: "the unit on the page and the unit claimed do not agree",
    CONTRADICTION: "two readers disagreed, and the field is held for a person",
    NOT_RUN: "no reading was attempted; the model could not be reached",
    PASSED: "the reading cleared every check",
}


def stage(*, status: str | None, failed_check: str | None,
          missing_reason: str | None, answer_was_on_a_routed_page: bool | None,
          found: bool) -> str:
    """Label one outcome with the stage that decided it."""
    if status is None or (missing_reason or "").startswith(
            "the extractor could not be reached"):
        return NOT_RUN
    if status == "verified":
        return PASSED
    if "disagree" in (missing_reason or ""):
        return CONTRADICTION
    if not found:
        # Nothing was returned. Whether that is the router's fault or the
        # model's depends on one thing: was the answer on a page we sent?
        if answer_was_on_a_routed_page is False:
            return ROUTER_MISS
        return EXTRACTION_MISS
    return BY_CHECK.get(failed_check or "", CELL_PROOF_MISS)


def summarise(stages: list[str]) -> dict:
    """Counts by stage, in a fixed order so two runs can be compared."""
    order = (PASSED, ROUTER_MISS, EXTRACTION_MISS, CITATION_MISS,
             PERIOD_MISMATCH, CELL_PROOF_MISS, UNIT_MISS, CONTRADICTION,
             NOT_RUN)
    counts = {name: stages.count(name) for name in order if stages.count(name)}
    return {"counts": counts,
            "advice": {name: ADVICE[name] for name in counts
                       if name != PASSED}}
