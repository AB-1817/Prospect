"""Point-in-time, exposure, risk, definitions, lifecycle and the audit package."""

from __future__ import annotations

import io
import subprocess
import sys
import zipfile
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from backend.models.core import Document, ExtractedField, Run
from backend.services import capacity, lifecycle, risk, semantics
from backend.services.engine import appraisal
from backend.tests.conftest import RUN
from backend.tests.test_trust import REASON, _reading, gate

D = Decimal


# ---------------------------------------------------------- split headings

def test_a_heading_split_over_three_lines_is_still_read(tmp_path):
    """"year ended March 31," over bare years, beside "ended June 30," / "2026"."""
    import fitz
    pdf = fitz.open()
    page = pdf.new_page(width=595, height=792)
    put = lambda x, y, t: page.insert_text((x, y), t, fontsize=8)  # noqa: E731
    put(150, 60, "Summary of restated consolidated statement of profit and loss")
    put(380, 80, "(in Rs. million, unless otherwise stated)")
    put(60, 100, "Particulars")
    put(310, 100, "For the period")
    put(395, 100, "For the year ended March 31,")
    put(310, 110, "ended June 30,")
    for x, year in ((395, "2026"), (443, "2025"), (491, "2024")):
        put(x, 110, year)
    put(330, 120, "2026")
    put(60, 140, "Restated Profit for the year, net of Tax")
    for x, v in ((340, "(177.37)"), (395, "508.80"), (443, "727.57"), (491, "685.43")):
        put(x, 140, v)
    pdf.new_page(), pdf.new_page()
    path = str(tmp_path / "split.pdf")
    pdf.save(path)
    row = "Restated Profit for the year, net of Tax (177.37) 508.80 727.57 685.43"
    right = {"pat_q1fy27": "(177.37)", "pat_fy26": "508.80",
             "pat_fy25": "727.57", "pat_fy24": "685.43"}
    for key in right:
        passed = [v for v in right.values() if gate(path, key, v, quote=row).passed]
        assert passed == [right[key]], key


# ----------------------------------------------------------- point in time

@pytest.fixture
def dated(db, api):
    for d in db.execute(select(Document)).scalars():
        d.published_on = "2026-10-10"
    _reading(db, "pat_q2fy27", "235.41", "RESULTS", "5", published="2026-11-05")
    _reading(db, "ebitda_fy26", "104.618", "UNDATED", "6", published=None)
    return db


class TestPointInTime:
    def test_november_results_are_not_known_in_october(self, dated):
        ap = appraisal.build(dated, RUN, as_of="2026-10-19")
        assert "pat_q2fy27" not in ap.facts
        assert "published on 2026-11-05" in ap.not_yet_public["pat_q2fy27"]
        assert "pat_q2fy27" in appraisal.build(dated, RUN, as_of="2026-11-05").facts

    def test_an_undated_document_is_not_assumed_to_be_old(self, dated):
        ap = appraisal.build(dated, RUN, as_of="2026-10-19")
        assert "is unknown" in ap.not_yet_public["ebitda_fy26"]

    def test_a_later_document_does_not_raise_a_conflict_in_the_past(self, dated):
        from backend.services import conflicts
        _reading(dated, "offer_for_sale_shares", "99", "LATE", "7",
                 published="2026-11-05")
        conflicts.scan(dated, RUN)
        assert "offer_for_sale_shares" in appraisal.build(
            dated, RUN, as_of="2026-10-19").facts
        assert "offer_for_sale_shares" in appraisal.build(
            dated, RUN, as_of="2026-11-06").withheld

    def test_the_comparison_lists_what_became_known(self, api, people, dated):
        body = api.get(f"/api/runs/{RUN}/point-in-time?dates=2026-11-05,2026-10-19",
                       headers=people["analyst"]).json()
        assert [v["as_of"] for v in body["views"]] == ["2026-10-19", "2026-11-05"]
        assert list(body["changes"][0]["added"]) == ["pat_q2fy27"]

    def test_the_decision_date_is_set_by_a_reviewer_and_recorded(
            self, api, people, dated):
        url = f"/api/runs/{RUN}/decision-date"
        body = {"decision_date": "2026-10-19", "rationale": REASON}
        assert api.put(url, json=body, headers=people["analyst"]).status_code == 403
        assert api.put(url, json=body, headers=people["reviewer"]
                       ).json()["decision_date"] == "2026-10-19"
        assert api.put(url, json={**body, "decision_date": "2026-13-40"},
                       headers=people["reviewer"]).status_code == 422
        keys = {m["key"] for m in api.get(f"/api/runs/{RUN}/risk-flags",
                headers=people["analyst"]).json()["flags"]
                if m["status"] == "not_assessed"}
        assert "after_listing" in keys


# ---------------------------------------------------------------- exposure

#: The RBI ceilings are measured against net worth as on March 31 of the
#: previous year (Master Circular - Exposure Norms, para 2.3.2.2), not
#: against Tier 1 capital, which is what this fixture used to say.
POSITION = {"simulated": True, "label": "test", "as_of": "x",
            "net_worth_prev_march_cr": 1000,
            "net_worth_prev_march_consolidated_cr": 1100,
            "aggregate_cme_solo_cr": 100, "aggregate_cme_consolidated_cr": 100,
            "direct_cme_solo_cr": 170, "group_exposure_cr": 0}


class TestCapacity:
    def test_the_tightest_limit_is_named_and_sets_the_largest_bid(self, tonbo):
        ap = appraisal.build(tonbo, RUN)
        r = capacity.assess(ap, D("40"), position=POSITION)
        # internal 12% of 1000 less 100 leaves 20; direct 20% less 170 leaves 30
        assert r["binding"] == "internal_aggregate"
        assert D(r["maximum_bid"]["value_cr"]) <= 20
        assert D(r["maximum_bid"]["lots"]) == 20 * 10_000_000 // (700 * 21)
        assert not r["within_every_limit"]
        assert r["simulated"] is True

    def test_below_one_per_cent_excludes_one_per_cent(self, tonbo):
        ap = appraisal.build(tonbo, RUN)
        rich = {**POSITION, "net_worth_prev_march_cr": 100000,
                "net_worth_prev_march_consolidated_cr": 100000,
                "group_exposure_cr": 0}
        r = capacity.assess(ap, D("40.09747"), position=rich)   # exactly 1%
        holding = next(x for x in r["limits"] if x["id"] == "internal_holding")
        assert holding["ceiling"] == "40.10" and holding["status"] == "breach"
        assert r["binding"] == "internal_holding"
        assert D(r["maximum_bid"]["shares"]) < D("572821")

    def test_a_missing_position_is_not_a_pass(self, tonbo):
        short = {k: v for k, v in POSITION.items() if k != "direct_cme_solo_cr"}
        r = capacity.assess(appraisal.build(tonbo, RUN), D("1"), position=short)
        assert not r["within_every_limit"] and r["untested"]

    def test_regulation_and_house_rules_stay_apart(self, tonbo):
        r = capacity.assess(appraisal.build(tonbo, RUN), D("1"), position=POSITION)
        assert {x["kind"] for x in r["limits"]} == {"regulatory", "internal"}
        assert all(x["kind"] == "regulatory" for x in r["limits"]
                   if x["id"].startswith("rbi_"))

    def test_the_regulatory_ceilings_rest_on_net_worth_not_tier_1(self):
        """The circular says net worth as on March 31 of the previous year.

        An earlier version of the limits file used Tier 1 capital, which is a
        different and usually larger number, so it overstated the headroom.
        """
        config = capacity._read(capacity.LIMITS)
        rbi = config["regulatory"]
        assert rbi["confirmed_against_primary_text"] is True
        assert rbi["citation"]["reference"].startswith("RBI/")
        assert "2.3.2.2" in rbi["citation"]["paragraphs"]
        for limit in rbi["limits"]:
            assert limit["base"].startswith("net_worth_prev_march"), limit["id"]

    def test_a_figure_recorded_as_null_is_not_tested_and_says_why(self, tonbo):
        """Null means nobody has published it. It must not read as zero."""
        unknown = {**POSITION, "net_worth_prev_march_consolidated_cr": None}
        r = capacity.assess(appraisal.build(tonbo, RUN), D("1"), position=unknown)
        row = next(x for x in r["limits"] if x["id"] == "rbi_aggregate_consolidated")
        assert row["status"] == "not tested"
        assert row["ceiling"] is None
        assert "not available" in row["why_not_tested"]
        assert not r["within_every_limit"], (
            "a limit nobody could test is not a limit the bid passed")

    def test_a_figure_that_is_not_a_number_is_not_tested(self, tonbo):
        bad = {**POSITION, "net_worth_prev_march_cr": "about a thousand"}
        r = capacity.assess(appraisal.build(tonbo, RUN), D("1"), position=bad)
        row = next(x for x in r["limits"] if x["id"] == "rbi_aggregate_solo")
        assert row["status"] == "not tested" and "not a number" in row["why_not_tested"]

    def test_zero_used_is_tested_and_is_not_confused_with_missing(self, tonbo):
        """Zero is a measurement; absent is not."""
        r = capacity.assess(appraisal.build(tonbo, RUN), D("1"),
                            position={**POSITION, "direct_cme_solo_cr": 0})
        row = next(x for x in r["limits"] if x["id"] == "rbi_direct_solo")
        assert row["status"] == "within" and D(row["used"]) == 0

    @pytest.mark.parametrize("bid", ["0", "-1", "-0.01"])
    def test_a_bid_has_to_be_positive(self, tonbo, bid):
        with pytest.raises(ValueError):
            capacity.assess(appraisal.build(tonbo, RUN), D(bid), position=POSITION)

    def test_every_figure_says_where_it_came_from(self, tonbo):
        """A limit is only as good as its weakest input, so each says which."""
        r = capacity.assess(appraisal.build(tonbo, RUN), D("1"))
        assert r["citation"]["title"].startswith("Master Circular")
        assert r["base_rule"].startswith("net worth as on March 31")
        bases = {b for row in r["limits"] for b in row["bases"]}
        assert "simulated" in bases, "the utilisation figures are invented"
        assert {"lower_bound_from_published", "published"} & bases, (
            "the capital base is published and should say so")
        used = r["position_provenance"]["aggregate_cme_solo_cr"]
        assert used["basis"] == "simulated" and used["source"]

    def test_it_is_not_shown_to_an_analyst(self, api, people):
        url = f"/api/runs/{RUN}/exposure-capacity?bid_cr="
        assert api.get(url + "40", headers=people["analyst"]).status_code == 403
        assert api.get(url + "40", headers=people["reviewer"]).status_code == 200
        for bad in ("-1", "0", "nan", "abc"):
            assert api.get(url + bad, headers=people["reviewer"]).status_code == 422


# -------------------------------------------------------------------- risk

class TestRisk:
    def test_flags_cite_their_figures_and_ask_rather_than_advise(self, tonbo_full):
        flags = {f.key: f for f in risk.assess(appraisal.build(tonbo_full, RUN))}
        profit = flags["profit_fall"]
        assert profit.status == "raised" and "-30.1%" in profit.finding
        assert {i["page"] for i in profit.inputs} == {329}
        assert profit.questions
        text = " ".join(str(f.to_dict()) for f in flags.values()).lower()
        for word in ("should subscribe", "should avoid", "we recommend", "buy"):
            assert word not in text

    def test_a_missing_input_is_not_a_clean_result(self, tonbo):
        flags = {f.key: f for f in risk.assess(appraisal.build(tonbo, RUN))}
        assert flags["cash_vs_profit_fy26"].status == "not_assessed"
        assert flags["litigation"].status == "not_assessed"


# ------------------------------------------------------------- definitions

class TestDefinitions:
    def test_the_two_issue_sizes_are_both_right(self, tonbo):
        facts = appraisal.build(tonbo, RUN).facts
        defs = semantics.definitions_for("issue_size", facts)
        a, b = semantics.explain(D("852.18"), defs), semantics.explain(D("852.09"), defs)
        assert a["matches"][0]["key"] == "gross_at_cap"
        assert b["matches"][0]["key"] == "net_of_employee_discount"
        assert "0.091" in b["detail"]
        assert not semantics.compare(D("852.18"), D("852.09"), definitions=defs).conflicts

    def test_an_unexplained_figure_stays_a_contradiction(self, tonbo):
        defs = semantics.definitions_for(
            "issue_size", appraisal.build(tonbo, RUN).facts)
        assert semantics.explain(D("852.50"), defs)["kind"] == "contradiction"
        assert semantics.compare(D("852.18"), D("852.50"), definitions=defs).conflicts

    def test_without_proof_a_difference_is_a_conflict(self):
        assert semantics.compare(D("852.18"), D("852.09")).conflicts

    def test_period_and_basis_are_compared_before_value(self):
        assert semantics.compare(D(1), D(2), period_a="FY2026",
                                 period_b="FY2025").kind == "different_period"
        assert semantics.compare(D(1), D(2), basis_a="standalone",
                                 basis_b="consolidated").kind == "different_basis"


# --------------------------------------------------------------- lifecycle

class TestLifecycle:
    M = {"allotment_date": "2026-10-21", "listing_date": "2026-10-23",
         "shares_allotted": "101", "acquisition_price": "700", "route": "anchor"}

    def at(self, db, on, price=None, m=None):
        return lifecycle.timeline(appraisal.build(db, RUN), m or self.M,
                                  on=date.fromisoformat(on), price=price)

    def test_half_unlocks_at_thirty_days_and_the_rest_at_ninety(self, tonbo):
        t = self.at(tonbo, "2026-11-19")["tranches"]
        assert [x["free_on"] for x in t] == ["2026-11-20", "2027-01-19"]
        assert [x["shares"] for x in t] == ["50", "51"], "every share is in a tranche"
        for day, free in (("2026-11-19", "0"), ("2026-11-20", "50"),
                          ("2027-01-19", "101")):
            assert self.at(tonbo, day)["shares_sellable"] == free

    def test_a_stop_loss_on_locked_shares_says_so(self, tonbo):
        early = self.at(tonbo, "2026-11-01", D("660"))
        assert early["stop_loss_price"] == "665.00"
        assert early["alert"]["triggered"]
        assert "none of the holding can be sold" in early["alert"]["message"]
        later = self.at(tonbo, "2026-12-01", D("660"))["alert"]["message"]
        assert "50 of 101" in later

    def test_nothing_is_assumed_before_allotment(self, tonbo):
        t = lifecycle.timeline(appraisal.build(tonbo, RUN), None, on=date(2026, 10, 1))
        assert t["tranches"] == [] and t["shares_sellable"] is None

    @pytest.mark.parametrize("bad", [
        {"allotment_date": "soon"}, {"shares_allotted": "-5"},
        {"shares_allotted": "1.5"}, {"acquisition_price": "NaN"}, {"x": "1"},
        {"allotment_date": "2026-10-21", "listing_date": "2026-10-20"}])
    def test_bad_entries_are_refused(self, bad):
        with pytest.raises(ValueError):
            lifecycle.check(bad)

    def test_entries_need_a_reviewer_and_a_source(self, api, people):
        url, body = f"/api/runs/{RUN}/lifecycle", {"milestones": self.M,
                                                   "rationale": REASON}
        assert api.put(url, json=body, headers=people["analyst"]).status_code == 403
        assert api.put(url, json={**body, "rationale": " "},
                       headers=people["reviewer"]).status_code == 422
        assert api.put(url, json=body, headers=people["reviewer"]).status_code == 200


# ----------------------------------------------------------- audit package

class TestPackage:
    def take(self, api, people, tmp_path):
        api.post(f"/api/runs/{RUN}/outputs", json={}, headers=people["reviewer"])
        reply = api.get(f"/api/runs/{RUN}/audit-package", headers=people["reviewer"])
        assert reply.status_code == 200
        zipfile.ZipFile(io.BytesIO(reply.content)).extractall(tmp_path / "pkg")
        return tmp_path / "pkg"

    def check(self, folder):
        done = subprocess.run([sys.executable, "-I", str(folder / "verify.py")],
                              capture_output=True, text=True)
        return done.returncode, done.stdout

    def test_it_verifies_with_nothing_but_python(self, api, people, tmp_path):
        folder = self.take(api, people, tmp_path)
        assert len(list((folder / "outputs").iterdir())) == 4
        code, said = self.check(folder)
        assert code == 0 and "VERIFIED" in said, said

    def test_any_alteration_is_found(self, api, people, tmp_path):
        folder = self.take(api, people, tmp_path)
        path = folder / "audit_chain.json"
        path.write_text(path.read_text("utf-8").replace(
            "Reviewer Person", "Someone Else", 1), "utf-8")
        code, said = self.check(folder)
        assert code == 1
        assert "changed: audit_chain.json" in said and "broken at event" in said

    def test_an_analyst_cannot_take_it(self, api, people):
        assert api.get(f"/api/runs/{RUN}/audit-package",
                       headers=people["analyst"]).status_code == 403


def test_the_case_says_whether_its_readings_are_seeded(api, people, db):
    assert api.get(f"/api/runs/{RUN}", headers=people["analyst"]
                   ).json()["data_origin"] == "seeded"
    db.execute(select(ExtractedField)).scalars().first().model_name = "some-model"
    db.commit()
    assert api.get(f"/api/runs/{RUN}", headers=people["analyst"]
                   ).json()["data_origin"] == "mixed"
    assert db.execute(select(Run)).scalar_one().issuer


class TestWhyThesePages:
    """When a field comes back empty, was the model ever shown the page?

    Answering that used to mean reading the router's code. The endpoint
    answers it from the running system, and changes nothing while doing so.
    """

    @pytest.fixture
    def rhp_id(self, tonbo_full, sources):
        """The seeded RHP row, pointed at the real file on this machine."""
        from pathlib import Path

        from backend.config import settings
        from backend.models.core import Document

        found = sorted(Path(settings.sources_dir).rglob("*RHP.pdf"))
        row = tonbo_full.query(Document).filter(
            Document.file_name.like("%RHP%")).first()
        row.stored_path = str(found[0])
        tonbo_full.commit()
        return row.id

    def test_it_lists_the_pages_in_the_order_the_router_ranks_them(
            self, api, people, rhp_id):
        body = api.get(f"/api/runs/{RUN}/fields/pat_fy26/routing"
                       f"?document_id={rhp_id}",
                       headers=people["reviewer"]).json()
        assert body["label"] == "Profit after tax, FY2026"
        assert body["keywords"], "the reader should see what the router matched on"
        ranks = [p["rank"] for p in body["pages"]]
        assert ranks == sorted(ranks)
        assert any(p["shown_to_the_model"] for p in body["pages"])

    def test_each_page_carries_the_columns_the_gate_would_use(
            self, api, people, rhp_id):
        body = api.get(f"/api/runs/{RUN}/fields/pat_fy26/routing"
                       f"?document_id={rhp_id}",
                       headers=people["reviewer"]).json()
        restated = next(p for p in body["pages"] if p["printed_page"] == 329)
        assert [c["period"] for c in restated["columns"]] == [
            "Q1FY2027", "FY2026", "FY2025", "FY2024"]

    def test_an_unknown_field_is_a_404(self, api, people, rhp_id):
        assert api.get(f"/api/runs/{RUN}/fields/not_a_field/routing"
                       f"?document_id={rhp_id}",
                       headers=people["reviewer"]).status_code == 404

    def test_a_document_outside_the_case_is_a_404(self, api, people):
        assert api.get(f"/api/runs/{RUN}/fields/pat_fy26/routing"
                       f"?document_id=99999",
                       headers=people["reviewer"]).status_code == 404

    def test_it_reads_nothing_and_stores_nothing(self, api, people, tonbo_full,
                                                 rhp_id):
        """A preview must not become a reading."""
        from backend.models.core import ExtractedField

        before = tonbo_full.query(ExtractedField).count()
        api.get(f"/api/runs/{RUN}/fields/pat_fy26/routing"
                f"?document_id={rhp_id}", headers=people["reviewer"])
        assert tonbo_full.query(ExtractedField).count() == before
