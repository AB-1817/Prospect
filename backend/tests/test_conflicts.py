"""Source hierarchy and conflict detection.

The system must never pick a value when documents disagree. These tests
hold it to that, and to the stricter rule behind it: any difference between
two printed figures is a difference worth showing a person.
"""

from decimal import Decimal as D

from backend.models import DocumentType as DT
from backend.services.conflicts import Candidate, detect, disagree, hierarchy


def C(fid, value, doc_type, name="doc", page=1, key="issue_size", unit="INR_CRORE"):
    canonical = None
    try:
        canonical = D(str(value))
    except Exception:  # noqa: BLE001
        pass
    return Candidate(fid, key, str(value), canonical, unit, doc_type, name, page)


class TestTheTonboConflicts:
    """The disagreements the reference case actually contains."""

    def test_issue_size_rhp_against_portal(self):
        c = detect("issue_size", "Issue size",
                   [C(1, "852.18", DT.RHP, "RHP", 84),
                    C(2, "852.09", DT.SNAPSHOT, "Chittorgarh")])
        assert c is not None and c.suggested_field_id == 1

    def test_a_nine_lakh_gap_is_not_rounding(self):
        # 0.09 crore on 852 crore is a 0.01% gap and still a real difference
        c = detect("issue_size", "Issue size",
                   [C(1, "852.18", DT.RHP), C(2, "852.09", DT.SNAPSHOT)])
        assert c is not None and c.gap_pct < D("0.02")

    def test_anchor_book_total(self):
        c = detect("anchor_total_value", "Anchor book",
                   [C(1, "255.36", DT.ANCHOR, "BSE letter"),
                    C(2, "255.35", DT.SNAPSHOT, "Portal")])
        assert c is not None and c.suggested_field_id == 1


class TestNothingIsChosen:
    def test_a_new_conflict_is_never_resolved(self):
        c = detect("x", "X", [C(1, "1", DT.RHP), C(2, "2", DT.SNAPSHOT)])
        assert c.resolved is False

    def test_the_higher_ranked_source_is_suggested_not_selected(self):
        c = detect("x", "X", [C(2, "852.09", DT.SNAPSHOT), C(1, "852.18", DT.RHP)])
        assert c.suggested_field_id == 1
        assert "not selected" in c.suggested_reason or "Nothing is selected" in c.suggested_reason

    def test_the_reason_explains_the_ranking(self):
        c = detect("x", "X", [C(1, "1", DT.RHP), C(2, "2", DT.SNAPSHOT)])
        assert "prospectus" in c.suggested_reason


class TestWhenNoConflictExists:
    def test_one_candidate_is_not_a_conflict(self):
        assert detect("x", "X", [C(1, "852.18", DT.RHP)]) is None

    def test_identical_values_agree(self):
        assert detect("x", "X", [C(1, "852.18", DT.RHP),
                                 C(2, "852.18", DT.SNAPSHOT)]) is None

    def test_trailing_zeros_are_the_same_number(self):
        assert detect("x", "X", [C(1, "852.18", DT.RHP),
                                 C(2, "852.180", DT.SNAPSHOT)]) is None

    def test_empty_candidates_are_ignored(self):
        assert detect("x", "X", [C(1, "852.18", DT.RHP), C(2, "", DT.SNAPSHOT)]) is None


class TestDisagree:
    def test_different_units_always_go_to_a_human(self):
        a = C(1, "852.18", DT.RHP, unit="INR_CRORE")
        b = C(2, "8521.8", DT.SNAPSHOT, unit="INR_MILLION")
        differs, _ = disagree(a, b)
        assert differs

    def test_text_values_compare_case_insensitively(self):
        a = C(1, "Tonbo Imaging India Limited", DT.RHP, unit=None)
        b = C(2, "tonbo imaging india limited", DT.SNAPSHOT, unit=None)
        assert not disagree(a, b)[0]

    def test_different_text_disagrees(self):
        a = C(1, "NSE and BSE", DT.RHP, unit=None)
        b = C(2, "NSE only", DT.SNAPSHOT, unit=None)
        assert disagree(a, b)[0]

    def test_a_caller_may_allow_slack_for_derived_values(self):
        a, b = C(1, "29.97", DT.RHP), C(2, "29.98", DT.SNAPSHOT)
        assert disagree(a, b)[0]                       # exact by default
        assert not disagree(a, b, tolerance=D("0.01"))[0]


class TestHierarchy:
    def test_six_tiers_prospectus_first(self):
        h = hierarchy()
        assert h[0][0] == 1 and "prospectus" in h[0][1]
        assert len(h) == 6

    def test_a_previous_note_ranks_last(self):
        assert "previous note" in hierarchy()[-1][1]

    def test_the_prospectus_outranks_every_other_source(self):
        for doc_type in (DT.SNAPSHOT, DT.ANCHOR, DT.EXCHANGE, DT.PREVIOUS_NOTE):
            c = detect("x", "X", [C(9, "2", doc_type), C(1, "1", DT.RHP)])
            assert c.suggested_field_id == 1
