"""Manage the people who may sign in.

    python -m backend.users add jdoe "J. Doe" reviewer
    python -m backend.users demo
    python -m backend.users list

`add` asks for the password, or makes one when none is typed. `demo` creates
one account per role with random passwords and writes them to
storage/demo_credentials.txt, which git ignores.
"""

from __future__ import annotations

import argparse
import getpass
import secrets
import sys

from sqlalchemy import select

from backend.config import settings
from backend.db import SessionLocal, engine
from backend.migrate import upgrade
from backend.models.core import User
from backend.services import auth

DEMO = [("analyst", "Demo Analyst"), ("reviewer", "Demo Reviewer"),
        ("approver", "Demo Approver"), ("admin", "Demo Admin")]


def ensure_demo_users(db) -> bool:
    """One account per role. Returns True if any were created."""
    path = settings.storage_dir / "demo_credentials.txt"
    lines = []
    for role, name in DEMO:
        if db.execute(select(User).where(User.username == role)).scalar_one_or_none():
            continue
        password = secrets.token_urlsafe(12)
        auth.create_user(db, role, name, role, password)
        lines.append(f"{role:10s} {password}")
    if lines:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    return bool(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.users")
    sub = parser.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("username")
    add.add_argument("display_name")
    add.add_argument("role", choices=auth.ROLES)
    sub.add_parser("demo")
    sub.add_parser("list")
    args = parser.parse_args(argv)

    upgrade(engine)
    db = SessionLocal()
    try:
        if args.cmd == "add":
            typed = getpass.getpass("Password (blank to generate): ")
            password = typed or secrets.token_urlsafe(12)
            auth.create_user(db, args.username, args.display_name, args.role, password)
            print(f"Created {args.username} as {args.role}."
                  + ("" if typed else f" Password: {password}"))
        elif args.cmd == "demo":
            made = ensure_demo_users(db)
            print(("Created demo accounts. " if made else "Demo accounts already exist. ")
                  + f"Passwords are in {settings.storage_dir / 'demo_credentials.txt'}")
        else:
            for u in db.execute(select(User).order_by(User.id)).scalars():
                print(f"{u.username:16s} {u.role:10s} {u.display_name}"
                      + ("" if u.active else "  (inactive)"))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
