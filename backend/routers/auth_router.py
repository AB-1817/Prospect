"""Signing in and out."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import User
from backend.routers.deps import Caller, caller
from backend.schemas.api import LoginIn
from backend.services import auth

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


@router.get("/me")
def me(who: Caller = Depends(caller)) -> dict:
    return _out(who.user)


@router.post("/logout")
def logout(who: Caller = Depends(caller), db: Session = Depends(get_db)) -> dict:
    auth.sign_out(db, who.token)
    return {"signed_out": True}
