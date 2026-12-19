"""The audit trail.

Append-only and hash-chained: a value is corrected by adding an event, not
by editing one. These tests prove the chain notices if anyone tries.
"""

from backend.models import AuditEvent
from backend.services.audit import (
    GENESIS,
    count,
    export_rows,
    record,
    verify_chain,
)

RUN = "test-run"


def seed(db):
    record(db, RUN, "document.ingested", subject="RHP", payload={"pages": 554})
    record(db, RUN, "field.extracted", subject="pat_fy26",
           after="508.80 INR_MILLION", source_ref="RHP p.329")
    record(db, RUN, "conflict.resolved", actor="Akash Bhuyan", actor_kind="human",
           subject="issue_size", before="852.09 (portal)", after="852.18 (RHP)",
           reason="the prospectus is the primary source")


class TestAppending:
    def test_events_are_numbered_from_one(self, db):
        seed(db)
        assert [e.seq for e in db.query(AuditEvent).order_by(AuditEvent.seq)] == [1, 2, 3]

    def test_the_first_event_seals_nothing_before_it(self, db):
        seed(db)
        assert db.query(AuditEvent).filter_by(seq=1).one().prev_hash == GENESIS

    def test_each_event_seals_the_one_before(self, db):
        seed(db)
        events = db.query(AuditEvent).order_by(AuditEvent.seq).all()
        for prev, nxt in zip(events, events[1:]):
            assert nxt.prev_hash == prev.entry_hash

    def test_runs_do_not_share_a_chain(self, db):
        seed(db)
        record(db, "other-run", "document.ingested", subject="RHP")
        assert count(db, RUN) == 3 and count(db, "other-run") == 1
        assert verify_chain(db, "other-run").intact


class TestVerification:
    def test_an_untouched_chain_verifies(self, db):
        seed(db)
        r = verify_chain(db, RUN)
        assert r.intact and r.length == 3

    def test_an_empty_run_is_intact(self, db):
        assert verify_chain(db, "nothing-here").intact

    def test_editing_a_value_breaks_the_chain(self, db):
        seed(db)
        ev = db.query(AuditEvent).filter_by(seq=2).one()
        ev.after_value = "999.99"
        db.commit()
        r = verify_chain(db, RUN)
        assert not r.intact and r.broken_at == 2 and "altered" in r.detail

    def test_editing_a_reason_breaks_the_chain(self, db):
        seed(db)
        ev = db.query(AuditEvent).filter_by(seq=3).one()
        ev.reason = "no reason given"
        db.commit()
        assert not verify_chain(db, RUN).intact

    def test_deleting_an_event_is_detected(self, db):
        seed(db)
        db.query(AuditEvent).filter_by(seq=2).delete()
        db.commit()
        r = verify_chain(db, RUN)
        assert not r.intact and "missing" in r.detail

    def test_restoring_the_value_makes_it_verify_again(self, db):
        seed(db)
        ev = db.query(AuditEvent).filter_by(seq=2).one()
        original = ev.after_value
        ev.after_value = "999.99"
        db.commit()
        assert not verify_chain(db, RUN).intact
        ev.after_value = original
        db.commit()
        assert verify_chain(db, RUN).intact


class TestExport:
    def test_export_carries_the_columns_an_inspector_needs(self, db):
        seed(db)
        row = export_rows(db, RUN)[0]
        for col in ("seq", "at", "actor", "action", "before_value",
                    "after_value", "reason", "prev_hash", "entry_hash"):
            assert col in row

    def test_a_human_correction_records_who_and_why(self, db):
        seed(db)
        row = next(r for r in export_rows(db, RUN) if r["action"] == "conflict.resolved")
        assert row["actor"] == "Akash Bhuyan" and row["actor_kind"] == "human"
        assert row["reason"] and row["before_value"] and row["after_value"]

    def test_export_is_ordered(self, db):
        seed(db)
        assert [r["seq"] for r in export_rows(db, RUN)] == [1, 2, 3]
