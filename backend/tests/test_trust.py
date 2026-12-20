"""The seven trust defects found in the audit, each reproduced and refused.

D01  the right page but the wrong year, row, unit or sign
D02  a caller who names their own role
D03  one case seeing another case's documents
D04  a "final" document nobody approved
D05  a correction with no evidence, or a reason that says nothing
D06  choosing a reading that never passed verification
D07  a settled conflict that new evidence contradicts

The documents here are drawn by the tests themselves, so this file needs none
of the supplied package and runs the same on a clean machine.
"""

from __future__ import annotations

import re
import zipfile
from decimal import Decimal

import fitz
import pytest
from sqlalchemy import select

from backend.models.core import (
    AuditEvent,
    Conflict,
    Confidentiality,
    Document,
    DocumentType,
    ExtractedField,
    FieldDecision,
    Release,
    Run,
    RunDocument,
    VerificationStatus,
)
from backend.services import conflicts, rationale
from backend.services.engine.appraisal import collect_facts
from backend.services.extractor.contract import Extraction
from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.extractor.pipeline import ExtractionPipeline
from backend.services.extractor.verifier import verify
from backend.services.parser.pdf_parser import build_page_labels, invert_labels, load
from backend.tests.conftest import RUN

REASON = "Read the statement on the cited page again and it states this figure."


# ------------------------------------------------------- a drawn statement

HEAD = ["For the quarter ended", "For the year ended", "For the year ended",
        "For the year ended"]
DATES = ["June 30, 2026", "March 31, 2026", "March 31, 2025", "March 31, 2024"]
COLUMNS = [300, 370, 440, 510]


def draw_statement(path, *, unit="Rs. in million", headings=True, title="", rows=None):
    """One page of restated figures, laid out the way a prospectus prints them."""
    pdf = fitz.open()
    page = pdf.new_page(width=612, height=792)
    page.insert_text((40, 60), title or "Restated Consolidated Statement of "
                     "Profit and Loss", fontsize=10)
    page.insert_text((40, 76), f"(All amounts are {unit}, unless otherwise stated)",
                     fontsize=8)
    if headings:
        for x, top, bottom in zip(COLUMNS, HEAD, DATES):
            page.insert_text((x, 100), top, fontsize=5)
            page.insert_text((x, 110), bottom, fontsize=7)
    for i, (label, cells) in enumerate(rows or [
        ("Revenue from operations", ["360.08", "3,626.48", "4,690.80", "4,281.89"]),
        ("Total income", ["380.10", "3,701.02", "4,742.33", "4,310.07"]),
        ("Profit/(loss) for the period/year",
         ["(177.37)", "508.80", "727.57", "685.43"]),
    ]):
        y = 140 + 18 * i
        page.insert_text((40, y), label, fontsize=8)
        for x, cell in zip(COLUMNS, cells):
            page.insert_text((x, y), cell, fontsize=8)
    for n in range(2):
        extra = pdf.new_page(width=612, height=792)
        extra.insert_text((40, 60), f"Notes to the accounts {n}", fontsize=9)
    pdf.save(path)
    pdf.close()
    return str(path)


PAT_ROW = "Profit/(loss) for the period/year (177.37) 508.80 727.57 685.43"


def gate(path, key, value, *, quote=PAT_ROW, unit="INR_MILLION", period=None):
    spec = load_catalogue().by_key(key)
    doc = load(path)
    labels = build_page_labels(doc)
    claim = Extraction(found=True, value=value, unit=unit, page=1, quote=quote,
                       period=period or spec.period, confidence=0.99)
    return verify(spec, claim, doc, [1, 2, 3], labels, invert_labels(labels))


class TestD01ExactCell:
    @pytest.fixture
    def page(self, tmp_path):
        return draw_statement(tmp_path / "s.pdf")

    def test_the_right_figure_is_accepted_and_the_cell_is_named(self, page):
        r = gate(page, "pat_fy26", "508.80")
        assert r.passed, r.reason
        assert r.cell["period"] == "FY2026"
        assert r.canonical_value == Decimal("50.88")

    @pytest.mark.parametrize("wrong", ["727.57", "685.43", "(177.37)", "177.37"])
    def test_a_neighbouring_period_is_refused(self, page, wrong):
        """727.57 is on the page, in the row, in the quote. It is not FY2026."""
        r = gate(page, "pat_fy26", wrong)
        assert not r.passed
        assert r.canonical_value is None, "a refused value must not be usable"

    def test_the_refusal_says_which_year_the_figure_belongs_to(self, page):
        r = gate(page, "pat_fy26", "727.57")
        assert r.failed_check == "cell_period"
        assert "FY2025" in r.reason

    def test_the_right_column_of_the_wrong_row_is_refused(self, page):
        r = gate(page, "pat_fy26", "3,626.48",
                 quote="Revenue from operations 360.08 3,626.48 4,690.80 4,281.89")
        assert not r.passed and r.failed_check == "cell_row"

    def test_a_loss_reported_as_a_profit_is_refused(self, page):
        r = gate(page, "pat_q1fy27", "177.37")
        assert not r.passed and r.failed_check in (
            "number_in_quote", "cell_sign")
        assert gate(page, "pat_q1fy27", "(177.37)").passed

    def test_a_scale_the_table_does_not_state_is_refused(self, page):
        assert not gate(page, "pat_fy26", "508.80", unit="INR_CRORE").passed

    def test_a_table_without_headings_proves_nothing(self, tmp_path):
        bare = draw_statement(tmp_path / "bare.pdf", headings=False)
        r = gate(bare, "pat_fy26", "508.80")
        assert not r.passed and r.failed_check == "cell_unproven"

    def test_a_model_cannot_talk_its_way_past_the_headings(self, page):
        """The reader's own claim about the period is not evidence."""
        assert not gate(page, "pat_fy26", "727.57", period="FY2026").passed

    @pytest.mark.parametrize("claimed", ["CRISIL BBB/Stable", "CRISIL BBB-/Stable"])
    def test_a_rating_keeps_its_sign(self, tmp_path, claimed):
        page = draw_statement(tmp_path / "r.pdf", title="CRISIL BBB+/Stable (Assigned)")
        assert gate(page, "credit_rating", "CRISIL BBB+/Stable", unit=None,
                    quote="CRISIL BBB+/Stable (Assigned)").passed
        assert not gate(page, "credit_rating", claimed, unit=None,
                        quote="CRISIL BBB+/Stable (Assigned)").passed

    def test_a_text_value_has_to_be_in_its_quotation(self, page):
        r = gate(page, "credit_rating", "CRISIL AAA", unit=None,
                 quote="Restated Consolidated Statement of Profit and Loss")
        assert not r.passed and r.failed_check == "text_in_quote"


# --------------------------------------------------------------- identity

class TestD02Identity:
    #: The only routes a stranger may reach, each for a stated reason.
    #: Anything added here is a decision, not an oversight: the test below
    #: fails the moment a route becomes public without being listed.
    PUBLIC = {
        "/api/health": "says what is configured, before anyone signs in",
        "/api/principles": "what the system will not do; it is published",
        "/api/auth/login": "the door",
        "/api/auth/roles": "what the demonstration door offers",
        "/api/auth/choose": "the demonstration door itself",
    }

    def test_the_public_routes_are_the_ones_we_meant(self, api):
        reachable = set()
        for route in api.app.routes:
            path = getattr(route, "path", "")
            if not path.startswith("/api"):
                continue
            for method in getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}:
                url = re.sub(r"\{run_id\}", RUN, path)
                url = re.sub(r"\{[^}]+\}", "1", url)
                if api.request(method, url).status_code != 401:
                    reachable.add(path)
        assert reachable == set(self.PUBLIC), (
            "a route changed who can reach it without the list being updated")

    def test_nothing_but_sign_in_and_health_answers_a_stranger(self, api):
        for route in api.app.routes:
            path = getattr(route, "path", "")
            if not path.startswith("/api") or path in self.PUBLIC:
                continue
            url = re.sub(r"\{run_id\}", RUN, path)
            url = re.sub(r"\{[^}]+\}", "1", url)
            for method in route.methods - {"HEAD", "OPTIONS"}:
                got = api.request(method, url).status_code
                assert got == 401, f"{method} {path} answered {got}"

    def test_the_old_role_headers_mean_nothing(self, api):
        forged = {"X-Prospect-Role": "admin",
                  "X-Prospect-User": "Chief Investment Officer"}
        assert api.get(f"/api/runs/{RUN}", headers=forged).status_code == 401

    def test_a_role_header_does_not_raise_a_real_session(self, api, people):
        headers = {**people["analyst"], "X-Prospect-Role": "admin"}
        assert api.post(f"/api/runs/{RUN}/outputs", json={},
                        headers=headers).status_code == 403

    def test_a_body_cannot_name_the_reviewer(self, api, people):
        reply = api.post(f"/api/runs/{RUN}/outputs",
                         json={"reviewer": "Chief Investment Officer"},
                         headers=people["reviewer"])
        assert reply.status_code == 422

    def test_signing_in_and_out(self, api, db):
        from backend.services import auth
        auth.create_user(db, "jdoe", "J. Doe", "reviewer", "a-long-password-1")
        bad = api.post("/api/auth/login", json={"username": "jdoe", "password": "x"})
        unknown = api.post("/api/auth/login", json={"username": "no", "password": "x"})
        assert bad.status_code == unknown.status_code == 401
        assert bad.json() == unknown.json(), "do not reveal which names exist"

        good = api.post("/api/auth/login", json={
            "username": "jdoe", "password": "a-long-password-1"}).json()
        headers = {"Authorization": f"Bearer {good['token']}"}
        assert api.get("/api/auth/me", headers=headers).json()["role"] == "reviewer"
        api.post("/api/auth/logout", headers=headers)
        assert api.get("/api/auth/me", headers=headers).status_code == 401

    def test_guessing_is_slowed_down(self, api, db):
        from backend.services import auth
        auth.create_user(db, "target", "Target", "approver", "a-long-password-1")
        codes = [api.post("/api/auth/login", json={
            "username": "target", "password": f"guess-{i}"}).status_code
            for i in range(7)]
        assert codes[0] == 401 and codes[-1] == 429
        auth._failures.clear()

    def test_passwords_and_tokens_are_not_stored(self, api, db):
        from backend.models.core import AuthSession
        from backend.services import auth
        auth.create_user(db, "kept", "Kept", "analyst", "a-long-password-1")
        token = api.post("/api/auth/login", json={
            "username": "kept", "password": "a-long-password-1"}).json()["token"]
        assert "a-long-password-1" not in str([
            u.password_hash for u in db.execute(select(auth.User)).scalars()])
        assert token not in {s.token_hash for s in
                             db.execute(select(AuthSession)).scalars()}


# -------------------------------------------------------------- isolation

class TestD03Isolation:
    def test_a_new_case_starts_with_no_documents(self, api, people):
        made = api.post("/api/runs", json={"issuer": "Other Co Ltd"},
                        headers=people["reviewer"]).json()
        assert made["documents"] == 0
        rows = api.get(f"/api/runs/{made['run_id']}/documents",
                       headers=people["reviewer"]).json()
        assert rows == []
        assert api.get(f"/api/runs/{made['run_id']}/exposure",
                       headers=people["reviewer"]).status_code == 404

    def test_another_cases_scan_is_not_this_cases_exception(self, api, people, db):
        db.add(Document(doc_id="X-1", file_name="other.pdf", stored_path="x.pdf",
                        doc_type=DocumentType.POLICY, checksum_sha256="e" * 64,
                        confidentiality=Confidentiality.CONFIDENTIAL,
                        page_count=2, is_scanned=True))
        db.commit()
        rows = api.get(f"/api/runs/{RUN}/exceptions",
                       headers=people["reviewer"]).json()
        assert not [r for r in rows if "other.pdf" in r["subject"]]

    def test_a_document_outside_the_case_is_not_evidence(
            self, api, people, db, tmp_path):
        path = draw_statement(tmp_path / "other.pdf")
        doc = Document(doc_id="X-2", file_name="other.pdf", stored_path=path,
                       doc_type=DocumentType.RHP, checksum_sha256="f" * 64,
                       page_count=3)
        db.add(doc)
        db.commit()
        reply = api.post(
            f"/api/runs/{RUN}/fields/pat_fy26/decision", headers=people["reviewer"],
            json={"override_value": "508.80", "override_unit": "INR_MILLION",
                  "rationale": REASON, "evidence": {
                      "document_id": doc.id, "page": 1, "quote": PAT_ROW}})
        assert reply.status_code == 422
        assert "not part of this case" in reply.json()["detail"]


# -------------------------------------------------------------- decisions

@pytest.fixture
def statement(db, api, tmp_path):
    """A statement drawn for this test and registered to the case."""
    doc = Document(doc_id="RHP-T", file_name="statement.pdf",
                   stored_path=draw_statement(tmp_path / "statement.pdf"),
                   doc_type=DocumentType.RHP, checksum_sha256="9" * 64,
                   page_count=3, published_on="2026-10-10")
    db.add(doc)
    db.flush()
    db.add(RunDocument(run_id=RUN, document_id=doc.id))
    db.commit()
    return doc


def correct(api, headers, doc, value, *, field="pat_fy26", quote=PAT_ROW,
            why=REASON, unit="INR_MILLION", page=1):
    return api.post(f"/api/runs/{RUN}/fields/{field}/decision", headers=headers,
                    json={"override_value": value, "override_unit": unit,
                          "rationale": why, "evidence": {
                              "document_id": doc.id, "page": page, "quote": quote}})


class TestD05Evidence:
    def test_a_correction_without_evidence_is_refused(self, api, people):
        reply = api.post(f"/api/runs/{RUN}/fields/pat_fy26/decision",
                         headers=people["reviewer"],
                         json={"override_value": "9999", "rationale": REASON,
                               "override_unit": "INR_CRORE"})
        assert reply.status_code == 422
        assert "needs its evidence" in reply.json()["detail"]

    def test_a_correction_the_page_does_not_support_is_refused(
            self, api, people, statement):
        reply = correct(api, people["reviewer"], statement, "9,999.00")
        assert reply.status_code == 422
        assert "does not support" in reply.json()["detail"]

    def test_a_reviewer_gets_no_pass_on_the_wrong_year(self, api, people, statement):
        reply = correct(api, people["reviewer"], statement, "727.57")
        assert reply.status_code == 422 and "FY2025" in reply.json()["detail"]

    def test_a_supported_correction_carries_its_own_source(
            self, api, people, statement, db):
        reply = correct(api, people["reviewer"], statement, "508.80")
        assert reply.status_code == 201, reply.text
        facts, _ = collect_facts(db, RUN)
        fact = facts["pat_fy26"]
        assert (fact.source_doc, fact.page) == ("statement.pdf", 1)
        assert fact.value == Decimal("50.88") and fact.origin == "reviewer"
        assert fact.checksum == "9" * 64

    @pytest.mark.parametrize("text", ["", "   ", "\u200b \u00a0", "...", "ok ok ok",
                                      "aaa aaa aaa aaa", "approved"])
    def test_a_reason_that_says_nothing_is_refused(self, api, people, statement, text):
        assert correct(api, people["reviewer"], statement, "508.80",
                       why=text).status_code == 422
        with pytest.raises(ValueError):
            rationale.require(text)

    def test_a_later_document_is_not_evidence(self, api, people, statement, db):
        db.execute(select(Run).where(Run.run_id == RUN)).scalar_one(
        ).decision_date = "2026-10-01"
        db.commit()
        reply = correct(api, people["reviewer"], statement, "508.80")
        assert reply.status_code == 422 and "after the decision date" in reply.text


class TestD06Choosing:
    def test_a_refused_reading_cannot_be_chosen(self, api, people, db):
        bad = ExtractedField(run_id=RUN, field_key="ebitda_fy26", label="EBITDA",
                             raw_value="1", status=VerificationStatus.FAILED)
        db.add(bad)
        db.commit()
        reply = api.post(f"/api/runs/{RUN}/fields/ebitda_fy26/decision",
                         headers=people["reviewer"],
                         json={"chosen_field_id": bad.id, "rationale": REASON})
        assert reply.status_code == 422
        assert "did not pass verification" in reply.json()["detail"]


def _reading(db, key, value, name, checksum, rank=DocumentType.EXCHANGE,
             published="2026-10-12"):
    doc = Document(doc_id=name, file_name=name, stored_path="x", doc_type=rank,
                   checksum_sha256=checksum * 64, page_count=1,
                   published_on=published)
    db.add(doc)
    db.flush()
    db.add(RunDocument(run_id=RUN, document_id=doc.id))
    ef = ExtractedField(run_id=RUN, field_key=key, label=key, raw_value=value,
                        canonical_text=value, canonical_unit="SHARES", page=1,
                        document_id=doc.id, status=VerificationStatus.VERIFIED,
                        quote=f"{value} shares", model_name="seed")
    db.add(ef)
    db.commit()
    return ef


class TestD07Reopening:
    KEY = "offer_for_sale_shares"

    def _settle(self, api, people, db):
        _reading(db, self.KEY, "12172800", "AD-1", "1")
        conflicts.scan(db, RUN)
        row = db.execute(select(Conflict).where(
            Conflict.field_key == self.KEY)).scalar_one()
        chosen = row.candidates[0]["field_id"]
        assert api.post(f"/api/runs/{RUN}/conflicts/{row.id}/resolve",
                        headers=people["reviewer"],
                        json={"chosen_field_id": chosen, "rationale": REASON}
                        ).status_code == 200
        return row

    def test_new_contradicting_evidence_reopens_the_question(self, api, people, db):
        row = self._settle(api, people, db)
        _reading(db, self.KEY, "12999999", "AD-2", "2")
        conflicts.scan(db, RUN)
        db.refresh(row)
        assert row.resolved is False and row.reopened == 1
        facts, withheld = collect_facts(db, RUN)
        assert self.KEY in withheld and self.KEY not in facts
        decision = db.execute(select(FieldDecision)).scalar_one()
        assert decision.superseded, "kept on record, no longer in force"
        assert db.execute(select(AuditEvent).where(
            AuditEvent.action == "conflict.reopened")).scalar_one()

    def test_agreeing_evidence_leaves_it_settled(self, api, people, db):
        row = self._settle(api, people, db)
        _reading(db, self.KEY, "12174046", "AD-3", "3")
        conflicts.scan(db, RUN)
        db.refresh(row)
        assert row.resolved is True

    def test_scanning_twice_changes_nothing(self, api, people, db):
        row = self._settle(api, people, db)
        for _ in range(2):
            assert conflicts.scan(db, RUN) == []
        db.refresh(row)
        assert row.resolved is True and not row.reopened

    def test_a_document_that_contradicts_a_correction_opens_one(
            self, api, people, statement, db):
        assert correct(api, people["reviewer"], statement, "508.80").status_code == 201
        ef = _reading(db, "pat_fy26", "72.757", "AD-4", "4")
        ef.canonical_unit = "INR_CRORE"
        db.commit()
        opened = conflicts.scan(db, RUN)
        assert [c.field_key for c in opened] == ["pat_fy26"]
        assert "pat_fy26" not in collect_facts(db, RUN)[0]


# ---------------------------------------------------------------- release

def close_everything(api, headers):
    """Sign off every item a reviewer is allowed to accept."""
    state = api.get(f"/api/runs/{RUN}/release-readiness", headers=headers).json()
    for b in state["blockers"]:
        if b["can_sign_off"]:
            reply = api.post(f"/api/runs/{RUN}/signoffs", headers=headers, json={
                "kind": b["kind"], "item_key": b["key"],
                "rationale": "Checked against the policy extract and accepted "
                             "for the committee to weigh."})
            assert reply.status_code == 201, reply.text


NOTE = {"note": "Reviewed the draft, its sources and every open item."}


class TestD04Release:
    def _draft(self, api, people):
        reply = api.post(f"/api/runs/{RUN}/outputs", json={},
                         headers=people["reviewer"])
        assert reply.status_code == 201, reply.text
        return reply.json()

    def test_generating_produces_a_draft_and_says_so(self, api, people):
        body = self._draft(api, people)
        assert body["status"] == "draft"
        assert all("DRAFT" in path for path in body["files"].values())
        with zipfile.ZipFile(body["files"]["ic_note"]) as z:
            headers = "".join(z.read(n).decode() for n in z.namelist()
                              if "header" in n)
        assert "DRAFT - NOT APPROVED" in headers and 'string="DRAFT"' in headers

    def test_open_items_block_approval(self, api, people):
        body = self._draft(api, people)
        reply = api.post(f"/api/runs/{RUN}/releases/{body['release_id']}/approve",
                         json=NOTE, headers=people["approver"])
        assert reply.status_code == 409
        assert reply.json()["detail"]["blockers"]

    @pytest.mark.parametrize("role", ["analyst", "reviewer", "admin"])
    def test_only_an_approver_approves(self, api, people, role):
        body = self._draft(api, people)
        close_everything(api, people["reviewer"])
        reply = api.post(f"/api/runs/{RUN}/releases/{body['release_id']}/approve",
                         json=NOTE, headers=people[role])
        assert reply.status_code == 403

    def test_a_preparer_cannot_approve_their_own_work(self, api, people):
        draft = api.post(f"/api/runs/{RUN}/outputs", json={},
                         headers=people["approver"]).json()
        close_everything(api, people["reviewer"])
        reply = api.post(f"/api/runs/{RUN}/releases/{draft['release_id']}/approve",
                         json=NOTE, headers=people["approver"])
        assert reply.status_code == 403
        assert "prepared it" in reply.json()["detail"]

    def test_the_full_path_ends_in_a_final_that_names_its_approver(
            self, api, people, db):
        draft = self._draft(api, people)
        close_everything(api, people["reviewer"])
        state = api.get(f"/api/runs/{RUN}/release-readiness",
                        headers=people["approver"]).json()
        assert state["ready"] and state["you_may_approve"], state["blockers"]
        reply = api.post(f"/api/runs/{RUN}/releases/{draft['release_id']}/approve",
                         json=NOTE, headers=people["approver"])
        assert reply.status_code == 201, reply.text
        body = reply.json()
        assert body["status"] == "approved"
        assert body["evidence_hash"] == draft["evidence_hash"]
        assert all("FINAL" in path for path in body["files"].values())
        with zipfile.ZipFile(body["files"]["ic_note"]) as z:
            text = "".join(z.read(n).decode() for n in z.namelist()
                           if n.endswith(".xml"))
        assert "FINAL - APPROVED by Approver Person" in text
        assert 'string="DRAFT"' not in text
        assert body["evidence_hash"] in text and body["policy_hash"] in text
        row = db.execute(select(Release).where(
            Release.status == "approved")).scalar_one()
        assert row.created_by == "Reviewer Person"
        assert row.approved_by == "Approver Person"

    def test_a_change_after_the_draft_voids_it_and_the_sign_offs(
            self, api, people, statement):
        draft = self._draft(api, people)
        close_everything(api, people["reviewer"])
        assert correct(api, people["reviewer"], statement, "508.80").status_code == 201
        state = api.get(f"/api/runs/{RUN}/release-readiness",
                        headers=people["approver"]).json()
        assert not state["ready"]
        assert "stale" in {b["kind"] for b in state["blockers"]}
        assert state["signoffs"] and not any(s["current"] for s in state["signoffs"])
        assert api.post(f"/api/runs/{RUN}/releases/{draft['release_id']}/approve",
                        json=NOTE, headers=people["approver"]).status_code == 409

    def test_a_failed_policy_check_cannot_be_signed_away(self, api, people, db):
        holding = db.execute(select(ExtractedField).where(
            ExtractedField.field_key == "promoter_holding_post")).scalar_one()
        holding.canonical_text = "95"            # leaves 5% free float, floor is 10%
        db.commit()
        reply = api.post(f"/api/runs/{RUN}/signoffs", headers=people["reviewer"],
                         json={"kind": "check", "item_key": "free_float_floor",
                               "rationale": REASON})
        assert reply.status_code == 422
        assert "cannot be signed off" in reply.json()["detail"]

    def test_an_altered_audit_trail_blocks_approval(self, api, people, db):
        self._draft(api, people)
        event = db.execute(select(AuditEvent)).scalars().first()
        event.actor = "someone else"
        db.commit()
        state = api.get(f"/api/runs/{RUN}/release-readiness",
                        headers=people["approver"]).json()
        assert "audit" in {b["kind"] for b in state["blockers"]}


# ------------------------------------------------------------- the model

class _Remote:
    remote = True
    model = "test-model"
    asked = 0

    def extract(self, *a, **k):
        self.asked += 1
        raise AssertionError("a confidential page was about to leave the machine")


def test_a_confidential_document_is_never_sent_to_a_remote_model(db, tmp_path):
    doc = Document(doc_id="C-1", file_name="policy.pdf",
                   stored_path=draw_statement(tmp_path / "p.pdf"),
                   doc_type=DocumentType.RHP, checksum_sha256="7" * 64,
                   confidentiality=Confidentiality.INTERNAL, page_count=3)
    db.add(doc)
    db.commit()
    reader = _Remote()
    with pytest.raises(PermissionError):
        ExtractionPipeline(db, RUN, llm=reader).run(doc)
    assert reader.asked == 0


class TestFiguresWithoutAPeriod:
    """A share count or a percentage still has to be the one that was named."""

    def _gate(self, value, page, quote):
        """Put one reading through the real gate against the real prospectus."""
        from pathlib import Path

        from backend.config import settings
        from backend.services.extractor.contract import Extraction
        from backend.services.extractor.field_catalogue import load_catalogue
        from backend.services.extractor.verifier import verify
        from backend.services.parser.pdf_parser import (
            build_page_labels,
            invert_labels,
            load,
        )

        found = sorted(Path(settings.sources_dir).rglob("*RHP.pdf"))
        if not found:
            pytest.skip("the supplied prospectus is not on this machine")
        doc = load(str(found[0]))
        labels = build_page_labels(doc)
        return verify(load_catalogue().by_key("promoter_holding_pre"),
                      Extraction(found=True, value=value, unit="PERCENT",
                                 page=page, quote=quote, confidence=1.0),
                      doc, list(range(1, doc.page_count + 1)), labels,
                      invert_labels(labels))

    def test_promoters_alone_are_not_promoters_and_promoter_group(self):
        """Read by the live model, and accepted until this check existed."""
        gate = self._gate("17.43", 115, "Total (A) 9,982,600 17.43")
        assert not gate.passed
        assert gate.failed_check == "cell_row"

    def test_the_promoters_and_promoter_group_row_is_accepted(self):
        gate = self._gate("18.57", 124, "1,06,42,300 - - 1,06,42,300 18.57")
        assert gate.passed, gate.reason


def test_a_seeded_case_does_not_score_itself(tonbo):
    from backend.models.core import ExtractedField
    from backend.services import scorecard
    from backend.services.engine import appraisal
    from backend.services.extractor.annotations import ANNOTATOR

    tonbo.query(ExtractedField).first().model_name = ANNOTATOR
    tonbo.commit()
    m = scorecard.build(tonbo, RUN, appraisal.build(tonbo, RUN)).get(
        "extraction_accuracy")
    assert m.value is None and "seeded" in m.caveats[0]


def test_one_figure_in_a_phrase_is_read_as_that_figure():
    from backend.services.extractor.pipeline import _figure_in

    assert _figure_in("Up to 12,174,046 Equity Shares") == "12,174,046"
    assert _figure_in("(177.37)") == "(177.37)"
    assert _figure_in("665 to 700") == "665 to 700"
    assert _figure_in("nil") == "nil"


class TestTheReaderChain:
    """Gemini first, Groq behind it, and the record naming who answered."""

    def _readers(self, monkeypatch, gemini_key="g", groq_key="q",
                 reader="groq"):
        from backend.config import settings

        monkeypatch.setattr(settings, "gemini_api_key", gemini_key)
        monkeypatch.setattr(settings, "groq_api_key", groq_key)
        monkeypatch.setattr(settings, "reader", reader)
        from backend.services.extractor import providers

        return providers

    def test_the_setting_decides_which_provider_reads_first(self, monkeypatch):
        """Which provider is usable changes with whose allowance is intact."""
        providers = self._readers(monkeypatch, reader="groq")
        reader = providers.get_extractor()
        assert reader.primary.model.startswith("openai/")
        assert reader.backup.model == "gemini-3.8-flash"

        providers = self._readers(monkeypatch, reader="gemini")
        reader = providers.get_extractor()
        assert reader.primary.model == "gemini-3.8-flash"
        assert reader.backup.model.startswith("openai/")

    def test_the_second_reading_comes_from_the_other_maker(self, monkeypatch):
        providers = self._readers(monkeypatch, reader="groq")
        assert providers.get_extractor().second.model == "gemini-3.8-flash", (
            "two models from different makers agreeing is better evidence "
            "than one model asked twice")

    def test_the_prompt_is_built_for_the_smaller_reader(self, monkeypatch):
        providers = self._readers(monkeypatch)
        reader = providers.get_extractor()
        assert reader.max_prompt_chars == providers.GroqExtractor.max_prompt_chars, (
            "one prompt is built and either reader may receive it, so it has "
            "to fit the tighter allowance")

    def test_one_configured_provider_is_used_alone(self, monkeypatch):
        providers = self._readers(monkeypatch, groq_key="", reader="gemini")
        alone = providers.get_extractor()
        assert alone.model == "gemini-3.8-flash"
        assert alone.second.model == "gemini-3.5-flash"

    def test_groq_alone_still_reads_critical_fields_twice(self, monkeypatch):
        """Same maker is weaker evidence, but it is still a second reading."""
        providers = self._readers(monkeypatch, gemini_key="", reader="groq")
        alone = providers.get_extractor()
        assert alone.model.startswith("openai/")
        assert alone.second is not None
        assert alone.second.model != alone.model
        assert alone.second.max_reply_tokens == 900, (
            "the smaller model has a lower per-minute output allowance")

    def test_naming_a_provider_with_no_key_falls_to_the_other(self, monkeypatch):
        providers = self._readers(monkeypatch, gemini_key="", reader="gemini")
        assert providers.get_extractor().model.startswith("openai/")

    def test_the_backup_answers_and_the_field_names_it(self, monkeypatch):
        from backend.services.extractor.contract import Extraction
        from backend.services.extractor.gemini import LlmReply
        from backend.services.extractor.providers import FallbackExtractor

        class Dead:
            model, available, second, max_prompt_chars = "dead-model", True, None, None

            def cached_reply(self, *a, **k):
                return None

            def extract(self, *a, **k):
                raise RuntimeError("503 the model is no longer available")

        class Alive:
            model, available, second, max_prompt_chars = "alive-model", True, None, 9000

            def extract(self, *a, **k):
                return LlmReply(Extraction(found=True, value="21", unit="SHARES",
                                           page=1, quote="Bid Lot: 21",
                                           confidence=1.0),
                                False, self.model, {})

        chain = FallbackExtractor(Dead(), Alive())
        assert chain.model == "dead-model"
        reply = chain.extract("read it")
        assert reply.extraction.value == "21"
        assert chain.model == "alive-model", (
            "the field row is written from reader.model straight after the "
            "call, so it must name the reader that actually answered")
        assert "dead-model could not answer" in chain.failures[0]

    def test_a_dead_chain_raises_rather_than_inventing(self, monkeypatch):
        from backend.services.extractor.providers import FallbackExtractor

        class Dead:
            model, available, second, max_prompt_chars = "dead", True, None, None

            def cached_reply(self, *a, **k):
                return None

            def extract(self, *a, **k):
                raise RuntimeError("no")

        class Absent(Dead):
            model, available = "absent", False

        with pytest.raises(RuntimeError):
            FallbackExtractor(Dead(), Absent()).extract("read it")


def test_a_provider_that_is_out_of_quota_is_not_asked_again():
    """One 429 is news; forty-six of them is a quarter of an hour wasted."""
    from backend.services.extractor.contract import Extraction
    from backend.services.extractor.gemini import LlmReply
    from backend.services.extractor.providers import FallbackExtractor

    class Spent:
        model, available, second, max_prompt_chars = "spent-model", True, None, None
        asked = 0

        def cached_reply(self, *a, **k):
            return None

        def extract(self, *a, **k):
            self.asked += 1
            raise RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your quota")

    class Alive:
        model, available, second, max_prompt_chars = "alive-model", True, None, None

        def extract(self, *a, **k):
            return LlmReply(Extraction(found=False, confidence=0.0), False,
                            self.model, {})

    primary = Spent()
    chain = FallbackExtractor(primary, Alive())
    for _ in range(5):
        chain.extract("read it")
    assert primary.asked == 1, "the spent provider should sit out the rest of the run"
    assert chain.resting
    assert len(chain.failures) == 1, "and say so once, not five times"


def test_a_resting_provider_still_serves_what_it_already_read():
    """Its allowance is spent, not its disk cache."""
    from backend.services.extractor.contract import Extraction
    from backend.services.extractor.gemini import LlmReply
    from backend.services.extractor.providers import FallbackExtractor

    answer = LlmReply(Extraction(found=True, value="700", unit="INR", page=1,
                                 quote="Rs. 700 per Equity Share", confidence=1.0),
                      True, "spent-model", {})

    class Spent:
        model, available, second, max_prompt_chars = "spent-model", True, None, None

        def cached_reply(self, *a, **k):
            return answer

        def extract(self, *a, **k):
            raise RuntimeError("429 quota")

    class Alive:
        model, available, second, max_prompt_chars = "alive-model", True, None, None
        asked = 0

        def extract(self, *a, **k):
            self.asked += 1
            return LlmReply(Extraction(found=False, confidence=0.0), False,
                            self.model, {})

    backup = Alive()
    chain = FallbackExtractor(Spent(), backup)
    chain.extract("read it")          # the live call fails, the backup answers
    reply = chain.extract("read it")  # now resting: the cache answers
    assert reply.extraction.value == "700"
    assert chain.model == "spent-model"
    assert backup.asked == 1, "the backup should not be asked for what is cached"


def _rhp_or_skip():
    """The real prospectus, or a skip when the package is not here."""
    from pathlib import Path

    from backend.config import settings

    found = sorted(Path(settings.sources_dir).rglob("*RHP.pdf"))
    if not found:
        pytest.skip("the supplied prospectus is not on this machine")
    return load(str(found[0]))


class TestWhatTheGateMayNarrow:
    """A reader that answers with a line, where a figure was asked for.

    Every figure inside the answer goes through the whole gate on its own,
    and one is taken only when exactly one survives. None of this relaxes a
    check: the page still has to prove the row, the column and the period.
    """

    def _spec(self, key):
        return load_catalogue().by_key(key)

    def test_a_money_mark_rules_a_candidate_out_of_a_count(self):
        from backend.services.extractor.verifier import _denominated_wrongly

        quote = "57,282,100 Equity Shares bearing face value \u20b92 each"
        spec = self._spec("post_issue_shares")
        assert _denominated_wrongly(spec, "2", quote), (
            "a share count is not printed with a rupee sign in front of it")
        assert not _denominated_wrongly(spec, "57282100", quote)

    def test_a_per_cent_mark_rules_a_candidate_out_of_an_amount(self):
        from backend.services.extractor.verifier import _denominated_wrongly

        quote = "TOTAL | 36,48,013 | 100.00% | 2,55,36,09,100.00"
        spec = self._spec("anchor_total_value")
        assert _denominated_wrongly(spec, "100.00", quote)
        assert not _denominated_wrongly(spec, "2553609100.00", quote)

    def test_a_count_field_is_untouched_by_the_per_cent_rule(self):
        from backend.services.extractor.verifier import _denominated_wrongly

        spec = self._spec("anchor_total_shares")
        assert not _denominated_wrongly(spec, "3648013",
                                        "TOTAL | 36,48,013 | 100.00%")

    def test_the_figures_inside_a_phrase_are_listed_once_each(self):
        from backend.services.extractor.verifier import _candidates

        assert _candidates("a) Bank Guarantees | 789.34 | 687.12 | 468.60") == [
            "789.34", "687.12", "468.60"]

    def test_a_whole_row_is_narrowed_to_the_figure_the_page_proves(self):
        """The FY2026 column settles which of four figures was meant."""
        doc = _rhp_or_skip()
        labels = build_page_labels(doc)
        spec = self._spec("contingent_liabilities_fy26")
        row = "a) Bank Guarantees | 789.34 | 687.12 | 468.60 | 426.77"
        gate = verify(spec, Extraction(found=True, value=row, unit="INR_MILLION",
                                       period="FY2026", page=379, quote=row,
                                       confidence=1.0),
                      doc, list(range(1, doc.page_count + 1)), labels,
                      invert_labels(labels))
        assert gate.passed, gate.reason
        assert str(gate.canonical_value) == "68.712"
        assert gate.narrowed_from == row, "the original wording stays on the record"
        assert any("only figure" in a for a in gate.advisories)


class TestACaptionMayNameTheRow:
    """A total or a date names nothing by itself; the table's caption does."""

    def test_a_date_row_under_a_named_table_is_accepted(self):
        doc = _rhp_or_skip()
        labels = build_page_labels(doc)
        gate = verify(load_catalogue().by_key("nav_per_share_fy26"),
                      Extraction(found=True, value="96.57", unit="INR",
                                 period="FY2026", page=140,
                                 quote="As on March 31, 2026 | 96.57",
                                 confidence=1.0),
                      doc, list(range(1, doc.page_count + 1)), labels,
                      invert_labels(labels))
        assert gate.passed, gate.reason

    def test_an_ordinary_row_still_has_to_name_itself(self):
        """The caption is not a pass for every row in the table."""
        from backend.services.extractor import cellproof

        spec = load_catalogue().by_key("nav_per_share_fy26")
        caption = "Reconciliation of Net Worth to Net Asset Value per Equity Share"
        assert cellproof._line_item(
            spec, "As on March 31, 2026", "As on March 31, 2026 96.57",
            caption) is None
        refused = cellproof._line_item(
            spec, "Number of Equity Shares at the end of the year",
            "Number of Equity Shares at the end of the year 57,282,100", caption)
        assert refused and "does not name" in refused

    def test_a_caption_that_does_not_name_the_field_is_no_help(self):
        from backend.services.extractor import cellproof

        spec = load_catalogue().by_key("nav_per_share_fy26")
        refused = cellproof._line_item(
            spec, "TOTAL", "TOTAL 96.57", "Allocation to Anchor Investors")
        assert refused and "does not name" in refused


class TestChoosingARole:
    """The demonstration door: pick a role, no password.

    What it must keep is the thing the refusals depend on -- the server
    still knows which account acted, so an approver is still refused on a
    case that account prepared. What it gives up is proof of who the person
    was, and it has to say so rather than let a viewer assume otherwise.

    The door is shut unless someone opens it, so these open it by hand. They
    used to rely on whatever `.env` the machine happened to have, which meant
    they passed here and failed on a clone with no `.env` at all.
    """

    @pytest.fixture(autouse=True)
    def _door_open(self, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "demo_roles", True)

    def test_it_is_shut_unless_somebody_opens_it(self):
        """The shipped default, which every deployment inherits.

        It was True once. A hosted API bakes the case documents into its
        image, so that default let anyone who found the URL choose
        `reviewer` and read the confidential exposure position -- the exact
        thing "no identity without a sign-in" promises cannot happen.
        """
        from backend.config import Settings

        assert Settings(_env_file=None).demo_roles is False

    def test_the_three_working_roles_are_offered(self, api):
        body = api.get("/api/auth/roles").json()
        assert body["enabled"] is True
        assert [r["role"] for r in body["roles"]] == [
            "analyst", "reviewer", "approver"]
        for role in body["roles"]:
            assert role["can"] and role["cannot"]

    def test_administrator_is_not_a_door(self, api):
        """A door marked "administrator, no password" invites trouble."""
        assert api.post("/api/auth/choose", json={"role": "admin"}).status_code == 422
        assert "admin" not in [r["role"] for r in
                               api.get("/api/auth/roles").json()["roles"]]

    def test_choosing_opens_a_real_session(self, api):
        body = api.post("/api/auth/choose", json={"role": "reviewer"}).json()
        who = api.get("/api/auth/me",
                      headers={"Authorization": f"Bearer {body['token']}"})
        assert who.status_code == 200
        assert who.json()["role"] == "reviewer"

    def test_it_says_plainly_what_was_not_proved(self, api):
        body = api.post("/api/auth/choose", json={"role": "analyst"}).json()
        assert "no password" in body["warning"]
        assert "not evidence of who" in body["warning"]

    def test_the_choice_is_written_to_the_trail(self, api, tonbo_full):
        from backend.models.core import AuditEvent

        api.post("/api/auth/choose", json={"role": "approver"})
        event = tonbo_full.query(AuditEvent).filter_by(
            action="auth.role_chosen").order_by(AuditEvent.seq.desc()).first()
        assert event is not None
        assert event.subject == "approver"
        assert "no password" in (event.reason or "")

    def test_an_analyst_who_walked_in_is_still_an_analyst(self, api):
        """No password does not mean no limits."""
        token = api.post("/api/auth/choose", json={"role": "analyst"}
                         ).json()["token"]
        refused = api.get(f"/api/runs/{RUN}/exposure-capacity?bid_cr=40",
                          headers={"Authorization": f"Bearer {token}"})
        assert refused.status_code == 403

    def test_it_can_be_switched_off(self, api, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "demo_roles", False)
        assert api.get("/api/auth/roles").json()["enabled"] is False
        refused = api.post("/api/auth/choose", json={"role": "reviewer"})
        assert refused.status_code == 403
        assert "username and password" in refused.json()["detail"]

    def test_the_password_door_still_works(self, api, tonbo_full):
        from backend.services import auth

        auth.create_user(tonbo_full, "someone", "A Person", "reviewer",
                         "a-long-enough-password")
        signed = api.post("/api/auth/login", json={"username": "someone",
                                                   "password": "a-long-enough-password"})
        assert signed.status_code == 200
