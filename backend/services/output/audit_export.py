"""The audit trail, as a file an inspector can read without the system.

The export carries the chain's own hashes, so the file can be checked
independently: recompute each entry hash from the previous one and the
event's own fields, and the sequence either holds or it does not. An audit
trail that can only be verified by the application that wrote it is not an
audit trail.

The verification result travels with the export rather than being left for
the reader to discover. If the chain is broken, the first line of the file
says so.
"""

from __future__ import annotations

import csv
from pathlib import Path

from sqlalchemy.orm import Session

from backend.services.audit import CSV_COLUMNS, export_rows, verify_chain


def generate(db: Session, run_id: str, path: str | Path) -> dict:
    """Write the chain to CSV and return the integrity report."""
    report = verify_chain(db, run_id)
    rows = export_rows(db, run_id)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        fh.write(f"# Prospect audit trail, run {run_id}\n")
        fh.write(f"# Chain integrity: {'INTACT' if report.intact else 'BROKEN'}"
                 f" — {report.detail}\n")
        fh.write("# Each row's entry_hash seals the row before it. To verify "
                 "independently: hash the event fields together with "
                 "prev_hash and compare with entry_hash.\n")
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS,
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    return {"path": str(path), "events": len(rows), **report.to_dict()}
