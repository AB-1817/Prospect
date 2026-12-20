"""Signing in and out."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import User
from backend.routers.deps import Caller, caller
from backend.config import settings
from backend.schemas.api import LoginIn, RoleIn
from backend.services import audit, auth

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _out(user: User) -> dict:
    return {"username": user.username, "name": user.display_name,
            "role": user.role}


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)) -> dict:
    try:
        signed = auth.sign_in(db, body.username, body.password)
    except auth.TooManyAttempts as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc)) from exc
    if signed is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "the username or the password is not right")
    token, user = signed
    return {"token": token, "user": _out(user)}


#: The roles the front page offers, in the order a case moves through
#: them. Admin is left out: it administers the system rather than working a
#: case, and a door marked "administrator, no password" invites trouble even
#: in a demonstration.
DEMO_ROLES = ("analyst", "reviewer", "approver")

#: Said on the screen and recorded in the trail, so nobody later mistakes a
#: chosen role for a person who signed in.
DEMO_WARNING = ("Anyone may choose this role: no password was asked for. "
                "Actions are recorded against the demonstration account for "
                "the role, which is not evidence of who performed them.")


@router.get("/roles")
def roles() -> dict:
    """The roles the front page may offer, and what each may do."""
    return {
        "enabled": settings.demo_roles,
        "warning": DEMO_WARNING if settings.demo_roles else "",
        "roles": [
            {"role": "analyst", "title": "Analyst",
             "can": "Read the case, the lineage and the audit trail.",
             "cannot": "Correct a figure, resolve a conflict, or see the "
                       "bank's confidential exposure position."},
            {"role": "reviewer", "title": "Reviewer",
             "can": "Correct figures against the page, resolve conflicts, "
                    "sign off open items and generate a draft.",
             "cannot": "Approve the release they prepared."},
            {"role": "approver", "title": "Approver",
             "can": "Approve a final release, once every blocking item is "
                    "closed on the same evidence.",
             "cannot": "Approve a case they helped prepare."},
        ],
    }


@router.post("/choose")
def choose(body: RoleIn, db: Session = Depends(get_db)) -> dict:
    """Enter as a role, without a password. Only when that is switched on.

    The session is a real one: the server still knows which account acted,
    so a correction is still attributable to it and an approver is still
    refused on a case that account prepared. What is lost is the proof that
    a particular person was behind it, which is why the warning travels with
    the response and the event is written to the trail.
    """
    if not settings.demo_roles:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "choosing a role is switched off on this installation; sign in "
            "with a username and password")
    if body.role not in DEMO_ROLES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"{body.role!r} is not a role you may choose")

    from backend.users import ensure_demo_users

    ensure_demo_users(db)
    user = db.execute(select(User).where(User.username == body.role)
                      ).scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"there is no {body.role} account on this installation")
    token = auth.start_session(db, user)
    audit.record(db, "system", "auth.role_chosen", actor=user.display_name,
                 actor_kind="human", subject=body.role, reason=DEMO_WARNING,
                 payload={"user_id": user.id})
    return {"token": token, "user": _out(user), "warning": DEMO_WARNING}


@router.get("/me")
def me(who: Caller = Depends(caller)) -> dict:
    return _out(who.user)


@router.post("/logout")
def logout(who: Caller = Depends(caller), db: Session = Depends(get_db)) -> dict:
    auth.sign_out(db, who.token)
    return {"signed_out": True}
