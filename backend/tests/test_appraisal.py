"""The appraisal, checked against the Tonbo case.

Every expected figure below was computed by hand from the supplied documents
before the code was written. If the engine and these numbers ever diverge,
one of them is wrong and the test says which.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from backend.models.core import (
    Conflict,
    Document,
    DocumentType,
    ExtractedField,
    FieldDecision,
    VerificationStatus,
)
from backend.services.engine import appraisal as ap
from backend.tests.conftest import RUN


@pytest.fixture
def built(tonbo):
    return ap.build(tonbo, RUN)


# ------------------------------------------------------------------ facts

def test_only_verified_readings_become_facts(tonbo):
    doc = tonbo.query(Document).filter_by(doc_type=DocumentType.RHP).one()
    tonbo.add(ExtractedField(
        run_id=RUN, field_key="revenue_fy26", label="Revenue, FY2026",
        raw_value="9999", canonical_value=999.9, canonical_unit="INR_CRORE",
        document_id=doc.id, page=300, quote="invented",
        status=VerificationStatus.FAILED))
    tonbo.commit()

    facts, _ = ap.collect_facts(tonbo, RUN)
    assert "revenue_fy26" not in facts, "a failed reading must not become a fact"
    assert "pat_fy26" in facts


def test_an_open_conflict_withholds_the_field(tonbo):
    tonbo.add(Conflict(
        run_id=RUN, field_key="offer_for_sale_shares",
        label="Offer for sale shares",
        candidates=[{"value": "12174046"}, {"value": "12172800"}],
        gap_pct=0.0106, resolved=False))
    tonbo.commit()

    facts, withheld = ap.collect_facts(tonbo, RUN)
    assert "offer_for_sale_shares" not in facts
    assert "offer_for_sale_shares" in withheld

    built = ap.build(tonbo, RUN)
    assert not built.metric("issue_size").ok, (
        "with the share count withheld the issue size must be blocked, "
        "not computed from one side of the disagreement")
    assert "offer_for_sale_shares" in built.metric("issue_size").blocked_reason


def test_a_reviewer_decision_outranks_a_reading_and_clears_the_conflict(tonbo):
    chosen = tonbo.query(ExtractedField).filter_by(
        field_key="offer_for_sale_shares").one()
    tonbo.add(Conflict(run_id=RUN, field_key="offer_for_sale_shares",
                       label="Offer for sale shares", candidates=[], resolved=False))
    tonbo.add(FieldDecision(
        run_id=RUN, field_key="offer_for_sale_shares", chosen_field_id=chosen.id,
        rationale="The RHP outranks the price band advertisement.",
        reviewer="A. Reviewer"))
    tonbo.commit()

    facts, withheld = ap.collect_facts(tonbo, RUN)
    assert withheld == {}
    f = facts["offer_for_sale_shares"]
    assert f.origin == "reviewer"
    assert f.reviewer == "A. Reviewer"
    assert f.value == Decimal("12174046")
    assert "Rationale: The RHP outranks" in f.comment


def test_a_fact_carries_a_citation(built):
    f = built.fact("pat_fy26")
    assert f.citation == "Tonbo imaging India limited RHP.pdf p.329"
    assert 'Quote: "Profit for the year 508.80"' in f.comment


# ---------------------------------------------------------------- metrics

@pytest.mark.parametrize("key, expected", [
    ("total_issue_shares", "12174046"),
    ("issue_size", "852.18322"),          # 12,174,046 x 700 / 1,00,00,000
    ("issue_size_lower", "809.574059"),   # 12,174,046 x 665 / 1,00,00,000
    ("market_cap_upper", "4009.747"),     # 5,72,82,100 x 700
    ("market_cap_lower", "3809.25965"),
    ("free_float_pct", "85.44"),          # 100 - 14.56
    ("one_pct_shares", "572821"),
    ("stop_loss_trigger", "665.00"),      # 700 less 5%
])
def test_metric_matches_the_hand_calculation(built, key, expected):
    m = built.metric(key)
    assert m is not None and m.ok, f"{key} did not compute: {m and m.blocked_reason}"
    assert m.value == Decimal(expected)


def test_pe_at_both_bands(built):
    assert built.metric("pe_upper").display() == "78.83x"
    assert built.metric("pe_lower").display() == "74.89x"


def test_price_to_book(built):
    # 700 / 106.64
    assert built.metric("price_to_book").display() == "6.56x"


def test_ronw_uses_unrounded_inputs(built):
    # 50.880 / 610.840 x 100
    m = built.metric("ronw")
    assert m.ok and m.display() == "8.33%"


def test_a_missing_input_blocks_rather_than_omits(built):
    m = built.metric("pat_margin_fy26")
    assert m is not None, "a metric with no inputs must still appear, blocked"
    assert not m.ok
    assert "revenue_fy26" in m.blocked_reason


def test_anchor_share_of_the_issue(tonbo):
    doc = tonbo.query(Document).filter_by(doc_type=DocumentType.ANCHOR).one()
    tonbo.add(ExtractedField(
        run_id=RUN, field_key="anchor_total_value", label="Anchor book value",
        raw_value="2,553.61", canonical_text="255.36091", canonical_unit="INR_CRORE",
        document_id=doc.id, page=2, quote="Rs. 2,553.61 million",
        status=VerificationStatus.VERIFIED))
    tonbo.commit()
    built = ap.build(tonbo, RUN)
    # 255.36091 / 852.18322 x 100
    assert built.metric("anchor_share").display() == "29.97%"


def test_every_metric_carries_its_formula_and_inputs(built):
    for key, m in built.metrics.items():
        if m.ok:
            assert m.formula, f"{key} computed without recording a formula"
            assert m.inputs, f"{key} computed without recording its inputs"


# ----------------------------------------------------------------- policy

def test_policy_runs_on_the_appraisal(built):
    by_id = {c.rule_id: c for c in built.checks}
    assert len(built.checks) == 7

    assert by_id["market_cap_floor"].status == "pass"
    assert by_id["market_cap_floor"].headroom == "Rs 2,009.75 Cr"

    assert by_id["free_float_floor"].status == "pass"

    # BBB+ clears BBB-, but the rating is on bank facilities, so not a pass.
    assert by_id["rating_floor"].status == "conditional"

    # Three full years are profitable; the stub-period loss is surfaced.
    tri = by_id["three_year_profitability"]
    assert tri.status == "pass"
    assert "pat_q1fy27" in tri.reason

    assert by_id["bank_holding_cap"].status == "manual_review"
    assert "572,821" in by_id["bank_holding_cap"].reason

    assert by_id["stop_loss"].status == "conditional"
    assert "665" in by_id["stop_loss"].actual


def test_every_check_is_stamped_with_the_policy_version(built):
    for c in built.checks:
        assert c.policy_version == built.policy_version
        assert c.policy_hash == built.policy_hash and len(c.policy_hash) == 16
        assert c.clause, f"{c.rule_id} has no clause reference"


def test_a_withheld_input_blocks_the_check_rather_than_passing_it(tonbo):
    tonbo.add(Conflict(run_id=RUN, field_key="promoter_holding_post",
                       label="Promoter holding, post-issue",
                       candidates=[], resolved=False))
    tonbo.commit()
    built = ap.build(tonbo, RUN)
    assert built.check("free_float_floor").status == "manual_review"
