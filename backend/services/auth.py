"""Who is asking, established by the server.

Identity is a signed-in session and nothing else. No request header or body
field can name a person or a role: the caller presents an opaque token, and
the name and role written into the audit trail are read from the user record
behind it.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models.core import AuthSession, User, utcnow

#: Least privileged first. Each role may read what the one before it may.
ROLES = ["analyst", "reviewer", "approver", "admin"]
MIN_PASSWORD = 12

_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        made = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt),
                              n=int(n), r=int(r), p=int(p))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(made.hex(), digest)


#: Compared against when the username is unknown, so that a wrong name and a
#: wrong password take the same time to refuse.
_DUMMY = hash_password(secrets.token_hex(16))


class TooManyAttempts(RuntimeError):
    pass


_failures: dict[str, list[float]] = {}
MAX_FAILURES, WINDOW = 5, 300.0


def _throttle(username: str) -> None:
    now = time.monotonic()
    recent = [t for t in _failures.get(username, []) if now - t < WINDOW]
    _failures[username] = recent
    if len(recent) >= MAX_FAILURES:
        raise TooManyAttempts(
            "too many failed sign-ins for this account; try again in a few minutes")


def create_user(db: Session, username: str, display_name: str, role: str,
                password: str) -> User:
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}; expected one of {', '.join(ROLES)}")
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"a password must be at least {MIN_PASSWORD} characters")
    username = username.strip().lower()
    if not username or not display_name.strip():
        raise ValueError("a user needs a username and a display name")
    if db.execute(select(User).where(User.username == username)).scalar_one_or_none():
        raise ValueError(f"a user named {username!r} already exists")
    user = User(username=username, display_name=display_name.strip(), role=role,
                password_hash=hash_password(password))
    db.add(user)
    db.commit()
    return user


def sign_in(db: Session, username: str, password: str) -> tuple[str, User] | None:
    name = username.strip().lower()
    _throttle(name)
    user = db.execute(select(User).where(User.username == name)).scalar_one_or_none()
    ok = check_password(password, user.password_hash if user else _DUMMY)
    if not (ok and user and user.active):
        _failures.setdefault(name, []).append(time.monotonic())
        return None
    _failures.pop(name, None)
    return start_session(db, user), user


def start_session(db: Session, user: User) -> str:
    """Open a session for a user who has already been identified."""
    token = secrets.token_urlsafe(32)
    db.add(AuthSession(token_hash=_digest(token), user_id=user.id,
                       expires_at=utcnow() + timedelta(hours=settings.session_hours)))
    db.commit()
    return token


def user_for(db: Session, token: str) -> User | None:
    row = db.execute(select(AuthSession).where(
        AuthSession.token_hash == _digest(token))).scalar_one_or_none()
    if row is None or row.revoked or row.expires_at <= utcnow():
        return None
    user = db.get(User, row.user_id)
    return user if user and user.active else None


def sign_out(db: Session, token: str) -> None:
    row = db.execute(select(AuthSession).where(
        AuthSession.token_hash == _digest(token))).scalar_one_or_none()
    if row:
        row.revoked = True
        db.commit()


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
