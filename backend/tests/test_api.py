"""The API, exercised through the app."""

from __future__ import annotations

import pytest

from backend.config import settings
from backend.models.core import (
    Conflict,
    Confidentiality,
    Document,
    DocumentType,
    ExtractedField,
    RunDocument,
)
from backend.services.extractor.field_catalogue import load_catalogue
from backend.tests.conftest import RUN
from backend.tests.test_trust import REASON

ANALYST = {"Authorization": "Bearer token-analyst"}
REVIEWER = {"Authorization": "Bearer token-reviewer"}


@pytest.fixture
def client(api, people):
    """Signed in as a reviewer unless a test says otherwise."""
    api.headers.update(REVIEWER)
    return api


# ---------------------------------------------------------------- meta

def test_health_reports_what_is_configured(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    # Against the catalogue itself: the count is a fact about the file, and
    # hard-coding it here only means editing two places to add a field.
    assert body["catalogue"]["fields"] == len(load_catalogue())
    assert body["policy"]["rules"] == 7
    assert "configured" in body["model"]


def test_the_principles_are_stated_and_stamped(client):
    body = client.get("/api/principles").json()
    assert len(body["rules"]) == 5
    assert any("sentence that contains it" in r for r in body["rules"])
    assert any("does not" in r.lower() or "No recommendation" in r
               for r in body["rules"])
    assert len(body["policy_hash"]) == 16


# ----------------------------------------------------------------- runs

def test_a_run_is_created_and_stamped_with_the_policy(client):
    created = client.post("/api/runs", json={"issuer": "Another Issuer Ltd"},
                          headers=REVIEWER)
    assert created.status_code == 201
    body = created.json()
    assert body["issuer"] == "Another Issuer Ltd"
    assert len(body["policy_hash"]) == 16
    assert body["audit_events"] == 1

    again = client.post("/api/runs",
                        json={"issuer": "x", "run_id": body["run_id"]},
                        headers=REVIEWER)
    assert again.status_code == 409


def test_an_unknown_run_is_a_404(client):
    assert client.get("/api/runs/does-not-exist").status_code == 404


def test_the_summary_pulls_the_whole_workspace_together(client):
    body = client.get(f"/api/runs/{RUN}/summary").json()
    assert body["issuer"] == "Tonbo Imaging India Limited"
    assert body["facts"] == 26   # 23 readings plus the three revenue placeholders
    assert body["metrics_computed"] > 10
    assert body["checks"]["pass"] == 3
    assert body["chain"]["intact"] is True
    assert body["blocking_exceptions"] == 0


# ------------------------------------------------------------- fields

def test_fields_carry_their_page_and_quote(client):
    rows = client.get(f"/api/runs/{RUN}/fields").json()
    assert len(rows) == 26
    pat = next(r for r in rows if r["field_key"] == "pat_fy26")
    assert pat["status"] == "verified"
    assert pat["page"] == 329
    assert pat["quote"] == "Profit for the year 508.80"
    assert pat["canonical_value"] == "50.880"
    assert pat["bbox"]["x0"] == 70.0
    assert pat["document_name"] == "Tonbo imaging India limited RHP.pdf"


def test_fields_can_be_filtered_and_a_bad_filter_is_rejected(client):
    assert len(client.get(f"/api/runs/{RUN}/fields?status=verified").json()) == 26
    assert client.get(f"/api/runs/{RUN}/fields?status=nonsense").status_code == 400


def test_the_catalogue_shows_what_has_not_been_read(client):
    body = client.get(f"/api/runs/{RUN}/catalogue").json()
    assert len(body["fields"]) == len(load_catalogue())
    keys = {f["key"] for f in body["fields"]}
    read = {r["field_key"] for r in client.get(f"/api/runs/{RUN}/fields").json()}
    assert keys - read, "the catalogue should exceed what the run has read"


def test_extraction_without_a_model_says_so_plainly(client, monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    reply = client.post(f"/api/runs/{RUN}/extraction", json={}, headers=ANALYST)
    assert reply.status_code == 503
    assert "GEMINI_API_KEY" in reply.json()["detail"]


def test_a_document_whose_file_is_gone_is_named_not_crashed(client, monkeypatch):
    """A record without its bytes is a known state, not a server fault.

    prospect.db is committed and storage/ is not, so a fresh clone holds
    rows describing documents it never received. The parser raised
    FileNotFoundError from inside the pass and the screen showed "Internal
    Server Error", which tells a reader nothing and suggests the system is
    broken rather than that a file needs uploading again.
    """
    from pathlib import Path as _Path

    real = _Path.exists
    monkeypatch.setattr(
        _Path, "exists",
        lambda self: False if str(self).endswith(".pdf") else real(self))

    reply = client.post(f"/api/runs/{RUN}/extraction", json={}, headers=ANALYST)

    assert reply.status_code == 202, (
        "a missing file is a document to pass over with a reason, not a "
        "500 that discards the whole pass")
    body = reply.json()
    assert body["skipped"], "the document should be named as passed over"
    reasons = " ".join(item["reason"] for item in body["skipped"])
    assert "not on this machine" in reasons
    assert "Upload the file again" in reasons, (
        "the reason has to say what to do about it")


# ---------------------------------------------------------- calculations

def test_metrics_carry_formula_and_inputs(client):
    rows = client.get(f"/api/runs/{RUN}/metrics").json()
    issue = next(r for r in rows if r["key"] == "issue_size")
    assert issue["value"] == "852.18322"
    assert issue["display"] == "Rs 852.18 Cr"
    assert issue["inputs"]
    assert issue["status"] == "computed"

    blocked = next(r for r in rows if r["key"] == "debt_to_equity")
    assert blocked["status"] == "blocked"
    assert "total_debt_fy26" in blocked["blocked_reason"]


def test_lineage_walks_a_number_back_to_its_pages(client):
    body = client.get(f"/api/runs/{RUN}/lineage/pe_upper").json()
    assert body["display"] == "78.83x"
    assert body["formula"] == "price_band_upper / diluted_eps_fy26"
    keys = {node["key"] for node in body["inputs"]}
    assert keys == {"price_band_upper", "diluted_eps_fy26"}
    for node in body["inputs"]:
        assert node["document"] == "Tonbo imaging India limited RHP.pdf"
        assert node["page"] == 138
        assert node["quote"]
        assert node["document_id"] is not None
        assert node["bbox"] is not None


def test_lineage_of_an_unknown_metric_is_a_404(client):
    assert client.get(f"/api/runs/{RUN}/lineage/nope").status_code == 404


# ------------------------------------------------------------ compliance

def test_checks_carry_clause_and_policy_hash(client):
    rows = client.get(f"/api/runs/{RUN}/checks").json()
    assert len(rows) == 7
    for row in rows:
        assert row["clause"]
        assert len(row["policy_hash"]) == 16
    by_id = {r["rule_id"]: r for r in rows}
    assert by_id["market_cap_floor"]["status"] == "pass"
    assert by_id["market_cap_floor"]["headroom"] == "Rs 2,009.75 Cr"
    assert by_id["rating_floor"]["status"] == "conditional"


def test_a_snapshot_needs_a_reviewer(client):
    assert client.post(f"/api/runs/{RUN}/checks/snapshot",
                       headers=ANALYST).status_code == 403
    assert client.post(f"/api/runs/{RUN}/checks/snapshot",
                       headers=REVIEWER).status_code == 200


def test_a_check_can_be_signed_off(client):
    reply = client.post(
        f"/api/runs/{RUN}/signoffs",
        json={"kind": "check", "item_key": "rating_floor",
              "rationale": "Confirmed with the rating agency that the rating "
                           "covers the instrument."})
    assert reply.status_code == 201
    rows = client.get(f"/api/runs/{RUN}/checks").json()
    note = next(r for r in rows if r["rule_id"] == "rating_floor")
    assert "rating agency" in note["reviewer_note"]
    assert note["signed_off_by"] == "Reviewer Person"

    events = client.get(f"/api/runs/{RUN}/audit").json()
    assert any(e["action"] == "policy.signed_off" for e in events)


# -------------------------------------------------------------- review

def test_a_conflict_is_listed_and_resolved_with_a_rationale(client, tonbo_full):
    reading = tonbo_full.query(ExtractedField).filter_by(
        field_key="offer_for_sale_shares").one()
    tonbo_full.add(Conflict(
        run_id=RUN, field_key="offer_for_sale_shares",
        label="Offer for sale shares",
        candidates=[{"field_id": reading.id, "value": "12,174,046",
                     "doc_name": "RHP", "page": 106, "rank": 1},
                    {"field_id": None, "value": "12,172,800",
                     "doc_name": "Price band ad", "page": 1, "rank": 2}],
        suggested_field_id=reading.id, gap_pct=0.0102, resolved=False))
    tonbo_full.commit()

    listed = client.get(f"/api/runs/{RUN}/conflicts").json()
    assert len(listed) == 1 and listed[0]["resolved"] is False
    assert "nothing is selected" in listed[0]["suggested_reason"]

    # the field is withheld while the conflict is open
    assert "offer_for_sale_shares" in \
        client.get(f"/api/runs/{RUN}/summary").json()["withheld"]

    conflict_id = listed[0]["id"]
    assert client.post(f"/api/runs/{RUN}/conflicts/{conflict_id}/resolve",
                       json={"chosen_field_id": reading.id,
                             "rationale": "The RHP outranks the advertisement."},
                       headers=ANALYST).status_code == 403

    resolved = client.post(
        f"/api/runs/{RUN}/conflicts/{conflict_id}/resolve",
        json={"chosen_field_id": reading.id,
              "rationale": "The RHP outranks the price band advertisement."},
        headers=REVIEWER)
    assert resolved.status_code == 200 and resolved.json()["resolved"] is True

    summary = client.get(f"/api/runs/{RUN}/summary").json()
    assert summary["withheld"] == {}

    events = client.get(f"/api/runs/{RUN}/audit").json()
    event = next(e for e in events if e["action"] == "conflict.resolved")
    assert event["actor_kind"] == "human"
    assert "RHP outranks" in event["reason"]


def test_resolving_twice_is_refused(client, tonbo_full):
    reading = tonbo_full.query(ExtractedField).filter_by(
        field_key="face_value").one()
    tonbo_full.add(Conflict(run_id=RUN, field_key="face_value",
                            label="Face value",
                            candidates=[{"field_id": reading.id, "value": "2"}],
                            resolved=False))
    tonbo_full.commit()
    cid = client.get(f"/api/runs/{RUN}/conflicts").json()[0]["id"]
    payload = {"chosen_field_id": reading.id, "rationale": "The prospectus is the authoritative source."}
    assert client.post(f"/api/runs/{RUN}/conflicts/{cid}/resolve",
                       json=payload, headers=REVIEWER).status_code == 200
    assert client.post(f"/api/runs/{RUN}/conflicts/{cid}/resolve",
                       json=payload, headers=REVIEWER).status_code == 409


def test_a_decision_must_actually_decide_something(client):
    reply = client.post(f"/api/runs/{RUN}/fields/pat_fy26/decision",
                        json={"rationale": REASON},
                        headers=REVIEWER)
    assert reply.status_code == 422
    assert "exactly one of the two" in reply.json()["detail"]


BAND = "Price Band: Rs. 665 to Rs. {} per Equity Share of face value of Rs. 2 each"


@pytest.fixture
def band(client, tonbo_full, tmp_path):
    """An addendum that states a revised band, one page per revision."""
    import fitz
    pdf = fitz.open()
    for top in ("710", "720"):
        pdf.new_page().insert_text((40, 80), BAND.format(top), fontsize=9)
    pdf.save(tmp_path / "addendum.pdf")
    doc = Document(doc_id="ADD-1", file_name="addendum.pdf",
                   stored_path=str(tmp_path / "addendum.pdf"),
                   doc_type=DocumentType.RHP, checksum_sha256="8" * 64, page_count=2)
    tonbo_full.add(doc)
    tonbo_full.flush()
    tonbo_full.add(RunDocument(run_id=RUN, document_id=doc.id))
    tonbo_full.commit()

    def send(top, page, why=REASON, unit="INR"):
        return client.post(
            f"/api/runs/{RUN}/fields/price_band_upper/decision",
            json={"override_value": top, "override_unit": unit, "rationale": why,
                  "evidence": {"document_id": doc.id, "page": page,
                               "quote": BAND.format(top)}})
    return send


def test_a_numeric_correction_must_state_its_unit(band):
    reply = band("710", 1, unit=None)
    assert reply.status_code == 422
    assert "crore becomes a million" in reply.json()["detail"]


def test_a_correction_moves_every_number_downstream(client, band):
    before = client.get(f"/api/runs/{RUN}/metrics").json()
    assert next(m for m in before
                if m["key"] == "market_cap_upper")["value"] == "4009.747"

    reply = band("710", 1)
    assert reply.status_code == 201, reply.text

    after = client.get(f"/api/runs/{RUN}/metrics").json()
    assert next(m for m in after
                if m["key"] == "market_cap_upper")["value"] == "4067.0291"

    fields = client.get(f"/api/runs/{RUN}/fields").json()
    original = next(f for f in fields if f["field_key"] == "price_band_upper")
    assert original["raw_value"] == "700", (
        "the extraction itself must not be edited by a correction")

    events = client.get(f"/api/runs/{RUN}/audit").json()
    event = next(e for e in events if e["action"] == "field.corrected")
    assert event["after_value"] == "710"
    assert event["actor"] == "Reviewer Person"
    assert event["source_ref"] == "ADD-1 p.1"


def test_a_second_correction_supersedes_the_first(client, band):
    assert band("710", 1).status_code == 201
    assert band("720", 2).status_code == 201
    decisions = client.get(f"/api/runs/{RUN}/decisions").json()
    assert len(decisions) == 2, "the earlier decision is kept, not replaced"
    assert [d["superseded"] for d in decisions] == [True, False]
    metrics = client.get(f"/api/runs/{RUN}/metrics").json()
    assert next(m for m in metrics
                if m["key"] == "market_cap_upper")["value"] == "4124.3112"


def test_the_source_hierarchy_is_published(client):
    rows = client.get(f"/api/runs/{RUN}/source-hierarchy").json()
    assert rows[0]["rank"] == 1
    assert "prospectus" in rows[0]["description"].lower() or \
        "rhp" in rows[0]["description"].lower()


# ------------------------------------------------------------ documents

def test_documents_are_listed_with_checksums(client):
    rows = client.get(f"/api/runs/{RUN}/documents", headers=ANALYST).json()
    assert len(rows) == 3
    assert all(len(r["checksum_sha256"]) == 64 for r in rows)
    assert all(r["readable"] for r in rows)


def test_a_confidential_document_is_listed_but_not_read(client, tonbo_full):
    doc = Document(doc_id="POLICY-001", file_name="Equity_Investments_IPO_Extract.pdf",
                   stored_path="storage/documents/dd/policy.pdf",
                   doc_type=DocumentType.POLICY,
                   confidentiality=Confidentiality.CONFIDENTIAL,
                   checksum_sha256="d" * 64, page_count=13, is_scanned=True)
    tonbo_full.add(doc)
    tonbo_full.flush()
    tonbo_full.add(RunDocument(run_id=RUN, document_id=doc.id))
    tonbo_full.commit()

    listed = client.get(f"/api/runs/{RUN}/documents", headers=ANALYST).json()
    entry = next(r for r in listed if r["doc_id"] == "POLICY-001")
    assert entry["readable"] is False, (
        "the document's existence is visible; its contents are not")

    denied = client.get(f"/api/documents/{doc.id}/pages/1.png", headers=ANALYST)
    assert denied.status_code == 403
    assert "classified confidential" in denied.json()["detail"]


def test_the_exposure_summary_is_gated_behind_a_reviewer(client):
    assert client.get(f"/api/runs/{RUN}/exposure",
                      headers=ANALYST).status_code == 403
    reply = client.get(f"/api/runs/{RUN}/exposure")
    assert reply.status_code == 404, "this case has no exposure summary"


# -------------------------------------------------------------- outputs

def test_a_release_needs_a_reviewer_and_then_produces_four_files(client):
    assert client.post(f"/api/runs/{RUN}/outputs", json={},
                       headers=ANALYST).status_code == 403

    reply = client.post(f"/api/runs/{RUN}/outputs", json={}, headers=REVIEWER)
    assert reply.status_code == 201
    body = reply.json()
    assert body["ok"] is True
    assert set(body["files"]) == {"working", "ic_note", "exceptions", "audit"}
    assert body["reconcile"]["status"] == "reconciled"
    assert body["reconcile"]["checked"] == body["reconcile"]["matched"]

    listed = client.get(f"/api/runs/{RUN}/outputs").json()
    assert len(listed) == 4
    working = next(o for o in listed if o["kind"] == "working")
    assert working["reconciled"] is True

    download = client.get(f"/api/outputs/{working['id']}/download",
                          headers=REVIEWER)
    assert download.status_code == 200
    assert download.content[:2] == b"PK", "an xlsx is a zip"


def test_a_file_changed_on_disk_is_not_served(client):
    body = client.post(f"/api/runs/{RUN}/outputs", json={},
                       headers=REVIEWER).json()
    listed = client.get(f"/api/runs/{RUN}/outputs").json()
    note = next(o for o in listed if o["kind"] == "ic_note")

    with open(body["files"]["ic_note"], "ab") as fh:
        fh.write(b"tampered")

    reply = client.get(f"/api/outputs/{note['id']}/download", headers=REVIEWER)
    assert reply.status_code == 409
    assert "no longer matches the checksum" in reply.json()["detail"]


def test_the_audit_chain_is_exportable_and_verifiable(client):
    client.post(f"/api/runs/{RUN}/outputs", json={}, headers=REVIEWER)

    chain = client.get(f"/api/runs/{RUN}/audit/verify").json()
    assert chain["intact"] is True and chain["length"] >= 4

    export = client.get(f"/api/runs/{RUN}/audit/export")
    assert export.status_code == 200
    text = export.text
    assert "Chain integrity: INTACT" in text
    assert "entry_hash" in text.splitlines()[2]


# ----------------------------------------------------------- the scorecard

def test_the_scorecard_reports_every_criterion_with_its_method(client):
    body = client.get(f"/api/runs/{RUN}/scorecard").json()
    assert body["total"] == 7
    for measure in body["measures"]:
        assert measure["method"] and measure["basis"], measure["key"]


def test_an_unmeasurable_criterion_is_null_and_not_zero(client):
    """Reporting zero would be a claim the system has not earned either way."""
    body = client.get(f"/api/runs/{RUN}/scorecard").json()
    productivity = next(m for m in body["measures"]
                        if m["key"] == "productivity")
    assert productivity["value"] is None
    assert productivity["measured"] is False
    assert productivity["caveats"]


def test_the_scorecard_stamps_what_it_was_measured_against(client):
    body = client.get(f"/api/runs/{RUN}/scorecard").json()
    assert body["gold_digest"] and body["policy_hash"]


def test_numerical_accuracy_appears_once_a_release_has_been_reconciled(client):
    before = client.get(f"/api/runs/{RUN}/scorecard").json()
    assert next(m for m in before["measures"]
                if m["key"] == "numerical_accuracy")["value"] is None

    client.post(f"/api/runs/{RUN}/outputs", json={}, headers=REVIEWER)

    after = client.get(f"/api/runs/{RUN}/scorecard").json()
    numerical = next(m for m in after["measures"]
                     if m["key"] == "numerical_accuracy")
    assert numerical["value"] == "100.00"
    assert numerical["numerator"] == numerical["denominator"] > 0


def test_the_gold_set_rows_carry_the_page_and_the_sentence(client):
    body = client.get(f"/api/runs/{RUN}/gold-set").json()
    assert body["rows"], "the gold set should not be empty"
    asserted = [r for r in body["rows"] if not r["absent"] and r["page"]]
    assert asserted
    assert all(r["quote"] for r in asserted), (
        "an annotation without its sentence cannot be checked by a reader")


def test_a_recorded_absence_carries_its_reason(client):
    body = client.get(f"/api/runs/{RUN}/gold-set").json()
    for row in body["rows"]:
        if row["absent"]:
            assert row["note"].strip(), row["key"]


def test_the_gold_set_counts_add_up_to_the_fields_judged(client):
    body = client.get(f"/api/runs/{RUN}/gold-set").json()
    tally = sum(body[k] for k in
                ("agree", "disagree", "missed", "invented", "absent_in_both"))
    assert tally == body["fields_judged"]


def test_every_gold_row_names_the_field_it_judges(client):
    """The UI keys rows by this, and a renamed field would break silently."""
    body = client.get(f"/api/runs/{RUN}/gold-set").json()
    assert all(row.get("key") for row in body["rows"])
