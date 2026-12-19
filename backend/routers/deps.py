"""Shared dependencies: the session, who is asking, and what they may see.

Access control here is deliberately small but real. The package this system
was built against classifies two of its documents as confidential, and the
governance note forbids exposing them beyond the authorised purpose. So the
rule is enforced where the content leaves the process -- page images, quoted
sentences, downloads -- rather than being left to the client to respect.
"""

from __future__ import annotations

from fastapi import Depends, Header, HTTPException, Path, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import settings
from backend.db import get_db
from backend.models.core import Confidentiality, Document, Run

#: Roles, least privileged first.
ROLES = ["analyst", "reviewer", "admin"]

#: The lowest role that may read a document's contents.
MAY_READ: dict[Confidentiality, str] = {
    Confidentiality.PUBLIC: "analyst",
    Confidentiality.INTERNAL: "analyst",
    Confidentiality.CONFIDENTIAL: "reviewer",
    Confidentiality.RESTRICTED: "admin",
}


class Caller:
    def __init__(self, role: str, name: str):
        self.role = role
        self.name = name

    @property
    def level(self) -> int:
        return ROLES.index(self.role)

    def may_read(self, confidentiality: Confidentiality) -> bool:
        return self.level >= ROLES.index(MAY_READ[confidentiality])

    def require_read(self, document: Document) -> None:
        if not self.may_read(document.confidentiality):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"{document.file_name} is classified "
                f"{document.confidentiality.value}; a "
                f"{MAY_READ[document.confidentiality]} role or above is needed "
                f"to read its contents. The document's existence, type and "
                f"checksum are visible to you; its text is not.")

    def require_at_least(self, role: str, action: str) -> None:
        if self.level < ROLES.index(role):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"{action} requires the {role} role or above")


def caller(
    x_prospect_role: str = Header(default="analyst"),
    x_prospect_user: str = Header(default=""),
) -> Caller:
    role = (x_prospect_role or "analyst").strip().lower()
    if role not in ROLES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"unknown role {role!r}; expected one of "
                            f"{', '.join(ROLES)}")
    return Caller(role, (x_prospect_user or "").strip()
                  or settings.default_reviewer)


def get_run(run_id: str = Path(...), db: Session = Depends(get_db)) -> Run:
    run = db.execute(select(Run).where(Run.run_id == run_id)).scalar_one_or_none()
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"no run named {run_id!r}")
    return run


def get_document(document_id: int = Path(...),
                 db: Session = Depends(get_db)) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"no document with id {document_id}")
    return doc
