"""The policy engine.

Four outcomes, never two. The cases that matter most are the ones where the
honest answer is "we cannot yet tell" - a rating on the wrong facility, an
exposure figure the prototype was never given, a market cap a rupee short.
"""

from decimal import Decimal as D

import pytest

from backend.services.policy.engine import (
    BLOCKED,
    CONDITIONAL,
    FAIL,
    MANUAL_REVIEW,
    PASS,
    PolicyEngine,
    Value,
    _grade,
    load_policy,
)


def V(key, value, unit=None, verified=True, **kw):
    return Value(key, value, unit, verified, **kw)


TONBO = {
    "credit_rating": V("credit_rating", "CRISIL BBB+/Stable on bank facilities"),
    "market_cap_upper": V("market_cap_upper", D("4009.747"), "INR_CRORE"),
    "pat_fy24": V("pat_fy24", D("68.543"), "INR_CRORE"),
    "pat_fy25": V("pat_fy25", D("72.757"), "INR_CRORE"),
    "pat_fy26": V("pat_fy26", D("50.880"), "INR_CRORE"),
    "pat_q1fy27": V("pat_q1fy27", D("-17.737"), "INR_CRORE"),
    "free_float_pct": V("free_float_pct", D("85.44"), "PERCENT"),
    "one_pct_shares": V("one_pct_shares", D("572821"), "SHARES",
                        note="worth Rs 40.10 Cr at Rs 700"),
    "stop_loss_trigger": V("stop_loss_trigger", D("665.00"), "INR"),
}


@pytest.fixture(scope="module")
def engine():
    return PolicyEngine()


def run(engine, rule_id, values):
    rule = next(r for r in engine.policy.rules if r["id"] == rule_id)
    return engine.evaluate(rule, values)


class TestPolicyFile:
    def test_seven_mandatory_checks(self):
        assert len(load_policy().rules) == 7

    def test_every_rule_names_its_clause(self):
        assert all(r.get("clause") for r in load_policy().rules)

    def test_the_hash_is_stable(self):
        assert load_policy().hash == load_policy().hash


class TestTonboOutcomes:
    """The seven checks against the real Tonbo figures."""

    def test_all_seven_are_evaluated(self, engine):
        assert len(engine.evaluate_all(TONBO)) == 7

    def test_market_cap_passes_with_headroom(self, engine):
        r = run(engine, "market_cap_floor", TONBO)
        assert r.status == PASS and r.headroom == "Rs 2,009.75 Cr"

    def test_three_year_profitability_passes(self, engine):
        assert run(engine, "three_year_profitability", TONBO).status == PASS

    def test_the_stub_period_loss_is_surfaced_not_buried(self, engine):
        r = run(engine, "three_year_profitability", TONBO)
        assert "pat_q1fy27" in r.reason and "exception" in r.reason

    def test_free_float_passes(self, engine):
        assert run(engine, "free_float_floor", TONBO).status == PASS

    def test_rating_is_conditional_not_a_pass(self, engine):
        # the grade clears the floor but the rating is on bank facilities
        r = run(engine, "rating_floor", TONBO)
        assert r.status == CONDITIONAL and "instrument" in r.reason

    def test_bank_holding_reports_the_maximum_permissible(self, engine):
        r = run(engine, "bank_holding_cap", TONBO)
        assert r.status == MANUAL_REVIEW and "572,821" in r.reason

    def test_group_exposure_is_held_for_review(self, engine):
        r = run(engine, "group_allotment_cap", TONBO)
        assert r.status == MANUAL_REVIEW

    def test_stop_loss_is_conditional_before_allotment(self, engine):
        r = run(engine, "stop_loss", TONBO)
        assert r.status == CONDITIONAL and "665" in r.actual


class TestThresholdEdges:
    def test_a_rupee_short_of_the_floor_fails(self, engine):
        vals = {**TONBO, "market_cap_upper": V("market_cap_upper", D("1999.99"), "INR_CRORE")}
        assert run(engine, "market_cap_floor", vals).status == FAIL

    def test_exactly_on_the_floor_passes(self, engine):
        vals = {**TONBO, "market_cap_upper": V("market_cap_upper", D("2000"), "INR_CRORE")}
        assert run(engine, "market_cap_floor", vals).status == PASS

    def test_a_loss_year_fails_the_three_year_test(self, engine):
        vals = {**TONBO, "pat_fy25": V("pat_fy25", D("-5"), "INR_CRORE")}
        r = run(engine, "three_year_profitability", vals)
        assert r.status == FAIL and "pat_fy25" in r.reason

    def test_free_float_just_under_ten_percent_fails(self, engine):
        vals = {**TONBO, "free_float_pct": V("free_float_pct", D("9.99"), "PERCENT")}
        assert run(engine, "free_float_floor", vals).status == FAIL

    def test_bank_holding_at_exactly_one_percent_fails(self, engine):
        # the rule reads "below 1%", so one per cent exactly is not within it
        vals = {**TONBO, "bank_holding_pct": V("bank_holding_pct", D("1"), "PERCENT")}
        assert run(engine, "bank_holding_cap", vals).status == FAIL

    def test_bank_holding_under_one_percent_passes(self, engine):
        vals = {**TONBO, "bank_holding_pct": V("bank_holding_pct", D("0.9"), "PERCENT")}
        assert run(engine, "bank_holding_cap", vals).status == PASS


class TestUncertaintyBlocks:
    """No conclusion may rest on an unverified input."""

    def test_an_unverified_input_blocks_the_check(self, engine):
        vals = {**TONBO,
                "market_cap_upper": V("market_cap_upper", D("4009.747"),
                                      "INR_CRORE", verified=False)}
        r = run(engine, "market_cap_floor", vals)
        assert r.status == BLOCKED and "verification" in r.reason

    def test_an_unverified_input_never_passes_by_accident(self, engine):
        vals = {**TONBO,
                "free_float_pct": V("free_float_pct", D("99"), "PERCENT", verified=False)}
        assert run(engine, "free_float_floor", vals).status != PASS

    def test_a_missing_input_is_manual_review_not_a_fail(self, engine):
        vals = {k: v for k, v in TONBO.items() if k != "market_cap_upper"}
        assert run(engine, "market_cap_floor", vals).status == MANUAL_REVIEW

    def test_an_unverified_pat_blocks_the_three_year_test(self, engine):
        vals = {**TONBO, "pat_fy24": V("pat_fy24", D("68.5"), "INR_CRORE", verified=False)}
        assert run(engine, "three_year_profitability", vals).status == BLOCKED


class TestRatingGrades:
    @pytest.mark.parametrize("text,expected", [
        ("CRISIL BBB+/Stable on bank facilities", "BBB+"),
        ("ICRA A-/Stable", "A-"),
        ("CARE BBB-/Stable", "BBB-"),
        ("IND AA+/Stable", "AA+"),
        ("CRISIL BB/Negative", "BB"),
    ])
    def test_grade_is_read_with_its_suffix(self, text, expected):
        assert _grade(text) == expected

    def test_a_grade_below_the_floor_fails(self, engine):
        vals = {**TONBO, "credit_rating": V("credit_rating", "CRISIL BB+/Stable")}
        r = run(engine, "rating_floor", vals)
        assert r.status == FAIL and "below the floor" in r.reason

    def test_an_unstable_outlook_is_conditional(self, engine):
        vals = {**TONBO, "credit_rating": V("credit_rating", "CRISIL BBB+/Negative")}
        r = run(engine, "rating_floor", vals)
        assert r.status == CONDITIONAL and "stable outlook is not stated" in r.reason

    def test_an_unreadable_rating_goes_to_review(self, engine):
        vals = {**TONBO, "credit_rating": V("credit_rating", "rating withdrawn")}
        assert run(engine, "rating_floor", vals).status == MANUAL_REVIEW


class TestProvenance:
    def test_every_result_stamps_the_policy_version(self, engine):
        for r in engine.evaluate_all(TONBO):
            assert r.policy_version and r.policy_hash

    def test_every_result_names_its_clause(self, engine):
        assert all(r.clause for r in engine.evaluate_all(TONBO))

    def test_results_carry_the_inputs_they_used(self, engine):
        r = run(engine, "market_cap_floor", TONBO)
        assert r.inputs and r.inputs[0]["key"] == "market_cap_upper"

    def test_a_result_serialises(self, engine):
        d = run(engine, "market_cap_floor", TONBO).to_dict()
        assert d["status"] == PASS and d["policy_hash"]
