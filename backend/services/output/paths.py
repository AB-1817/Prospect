"""Where generated files live, and how versions are numbered.

Regeneration never overwrites. v1 stays on disk after v2 is written, because
an audit that cannot see the earlier draft cannot tell what changed.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models.core import OutputVersion

#: kind -> (file stem, extension)
KINDS = {
    "working": ("IPO_Working", ".xlsx"),
    "ic_note": ("IC_Note", ".docx"),
    "exceptions": ("Exception_Report", ".xlsx"),
    "audit": ("Audit_Trail", ".csv"),
}


def output_dir(run_id: str) -> Path:
    d = Path(settings.storage_dir) / "outputs" / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def next_version(db: Session, run_id: str, kind: str) -> int:
    current = db.execute(
        select(func.max(OutputVersion.version))
        .where(OutputVersion.run_id == run_id, OutputVersion.kind == kind)
    ).scalar()
    return (current or 0) + 1


def file_name(kind: str, version: int, status: str = "draft") -> str:
    """A draft says so in its name, so it cannot be mistaken in a folder."""
    stem, ext = KINDS[kind]
    mark = "FINAL" if status == "approved" else "DRAFT"
    return f"{stem}_v{version}_{mark}{ext}"


def target(run_id: str, kind: str, version: int, status: str = "draft") -> Path:
    return output_dir(run_id) / file_name(kind, version, status)


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
