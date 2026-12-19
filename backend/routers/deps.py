"""Shared dependencies: the session, who is asking, and what they may see.

Identity comes from a signed-in session and nowhere else. A header or a body
field that names a person or a role is not read at all, so there is nothing
to forge. Document classification is then enforced where content leaves the
process -- page images, quoted sentences, downloads -- rather than being left
to the client to respect.
"""

from __future__ import annotations

from fastapi import Depends, Header, HTTPException, Path, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import Confidentiality, Document, Run, User
from backend.services import auth
from backend.services.auth import ROLES

#: The lowest role that may read a document's contents.
MAY_READ: dict[Confidentiality, str] = {
    Confidentiality.PUBLIC: "analyst",
    Confidentiality.INTERNAL: "analyst",
    Confidentiality.CONFIDENTIAL: "reviewer",
    Confidentiality.RESTRICTED: "admin",
}


class Caller:
    """The person behind the session token, as the user record names them."""

    def __init__(self, user: User, token: str = ""):
        self.user = user
        self.token = token

    @property
    def id(self) -> int:
        return self.user.id

    @property
    def role(self) -> str:
        return self.user.role

    @property
    def name(self) -> str:
        return self.user.display_name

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


def caller(authorization: str = Header(default=""),
           db: Session = Depends(get_db)) -> Caller:
    scheme, _, token = authorization.partition(" ")
    token = token.strip()
    user = (auth.user_for(db, token)
            if scheme.lower() == "bearer" and token else None)
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "sign in to continue; this request carries no valid session",
            headers={"WWW-Authenticate": "Bearer"})
    return Caller(user, token)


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
