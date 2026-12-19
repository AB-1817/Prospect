"""Labelling a miss with the stage that lost it.

"Coverage is 61%" tells you nothing about what to do next. These labels do,
so they have to be right: a router miss and a refusal by the cell proof lead
to completely different work, and reporting one as the other sends someone
to the wrong file.
"""

from __future__ import annotations

import pytest

from backend.services.extractor import diagnosis as d


def label(**kw):
    base = dict(status="failed", failed_check=None, missing_reason="",
                answer_was_on_a_routed_page=None, found=True)
    return d.stage(**{**base, **kw})


def test_a_verified_reading_is_labelled_passed():
    assert label(status="verified") == d.PASSED


def test_no_reading_at_all_is_not_run():
    assert label(status=None) == d.NOT_RUN
    assert label(missing_reason="the extractor could not be reached: 503") == d.NOT_RUN


def test_nothing_found_on_a_page_we_never_showed_is_the_router():
    assert label(status="missing", found=False,
                 answer_was_on_a_routed_page=False) == d.ROUTER_MISS


def test_nothing_found_on_a_page_we_did_show_is_the_model():
    assert label(status="missing", found=False,
                 answer_was_on_a_routed_page=True) == d.EXTRACTION_MISS


def test_an_unknown_routing_answer_does_not_blame_the_router():
    """Without a gold page we cannot tell, and guessing would mislead."""
    assert label(status="missing", found=False,
                 answer_was_on_a_routed_page=None) == d.EXTRACTION_MISS


@pytest.mark.parametrize("check,expected", [
    ("quote_on_page", d.CITATION_MISS),
    ("number_in_quote", d.CITATION_MISS),
    ("page_in_scope", d.CITATION_MISS),
    ("cell_period", d.PERIOD_MISMATCH),
    ("period_matches", d.PERIOD_MISMATCH),
    ("cell_row", d.CELL_PROOF_MISS),
    ("cell_unproven", d.CELL_PROOF_MISS),
    ("unit_plausible", d.UNIT_MISS),
])
def test_each_failed_check_points_at_its_own_stage(check, expected):
    assert label(failed_check=check) == expected


def test_a_disagreement_is_its_own_stage():
    assert label(missing_reason="two independent readings of X disagree - ...") \
        == d.CONTRADICTION


def test_an_unrecognised_check_is_not_silently_counted_as_a_pass():
    assert label(failed_check="something_new") != d.PASSED


def test_every_stage_carries_advice_except_the_one_that_needs_none():
    summary = d.summarise([d.PASSED, d.ROUTER_MISS, d.ROUTER_MISS, d.CITATION_MISS])
    assert summary["counts"] == {"PASSED": 1, "ROUTER_MISS": 2, "CITATION_MISS": 1}
    assert set(summary["advice"]) == {"ROUTER_MISS", "CITATION_MISS"}
    assert "section map" in summary["advice"]["ROUTER_MISS"]


def test_the_order_is_fixed_so_two_runs_can_be_compared():
    first = d.summarise([d.CITATION_MISS, d.PASSED])
    again = d.summarise([d.PASSED, d.CITATION_MISS])
    assert list(first["counts"]) == list(again["counts"]) == ["PASSED", "CITATION_MISS"]


def test_every_check_the_gate_can_fail_has_a_stage():
    """A new check must be classified, not fall through to a default."""
    from backend.services.extractor import verifier

    import inspect

    #: Recorded only when they pass, so they are never a failed check.
    pass_only = {"cell_proven"}
    source = inspect.getsource(verifier)
    named = set(d.BY_CHECK) | pass_only
    for line in source.splitlines():
        if 'Check("' in line:
            name = line.split('Check("', 1)[1].split('"', 1)[0]
            assert name in named, f"the gate can fail {name!r} and no stage covers it"
