"""Bring an existing database up to the current schema.

Additive only: new tables are created and new nullable columns are added.
Nothing is dropped, renamed or rewritten, so an older database keeps every
run, decision and audit event it holds.
"""

from __future__ import annotations

import logging

from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Engine

from backend.db import Base

log = logging.getLogger(__name__)


def upgrade(engine: Engine) -> list[str]:
    import backend.models  # noqa: F401  - registers the tables

    existing = set(inspect(engine).get_table_names())
    Base.metadata.create_all(bind=engine)

    added: list[str] = []
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing:
                continue
            have = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in have:
                    continue
                kind = column.type.compile(dialect=engine.dialect)
                conn.execute(text(
                    f'ALTER TABLE {table.name} ADD COLUMN "{column.name}" {kind}'))
                added.append(f"{table.name}.{column.name}")
        if existing and "run_documents" not in existing:
            _link_documents(conn)
    if added:
        log.info("schema upgraded: %s", ", ".join(added))
    return added


def _link_documents(conn) -> None:
    """Derive case membership for documents registered before it existed.

    The audit trail of each run names the documents it ingested, which is the
    only reliable record of which case a document was added to.
    """
    from backend.models.core import AuditEvent, Document, RunDocument, utcnow

    ids = {r.doc_id: r.id for r in conn.execute(
        select(Document.__table__.c.doc_id, Document.__table__.c.id))}
    t = AuditEvent.__table__
    pairs = {
        (e.run_id, ids[e.subject]) for e in conn.execute(
            select(t.c.run_id, t.c.subject).where(t.c.action.in_(
                ["document.ingested", "document.already_present"])))
        if e.subject in ids
    }
    for run_id, document_id in sorted(pairs):
        conn.execute(RunDocument.__table__.insert().values(
            run_id=run_id, document_id=document_id, added_by="migration",
            added_at=utcnow()))
