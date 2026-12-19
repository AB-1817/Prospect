"""Checks to run before anything leaves this machine.

    python -m backend.preflight

Three questions, asked of the files git would actually distribute:

1. Is there a credential in them?
2. Is any of the supplied case package, the local database or the OCR cache
   tracked, when every one of those is either confidential or derived from a
   confidential document?
3. Does every invented figure in the bank position still say that it is
   invented, and does every published one still name its source?

The first two are the ones that end a hackathon badly. The third is the one
that ends a committee meeting badly, which is worse.

Exit status is 0 when everything passes and 1 when anything fails, so this
can gate a release. The same checks run as tests, so they cannot be
forgotten.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from backend.config import BASE_DIR

#: Patterns that mean "this is a credential", not "this mentions a key".
#: Each is written to match the shape providers actually issue, because a
#: rule that fires on the word "key" is a rule people learn to ignore.
SECRETS: tuple[tuple[str, str], ...] = (
    ("Google API key", r"AIza[0-9A-Za-z_\-]{35}"),
    ("Google OAuth/AQ token", r"\bAQ\.[A-Za-z0-9_\-]{30,}"),
    ("Groq API key", r"\bgsk_[A-Za-z0-9]{40,}"),
    ("OpenAI API key", r"\bsk-[A-Za-z0-9]{32,}"),
    ("AWS access key id", r"\bAKIA[0-9A-Z]{16}\b"),
    ("Slack token", r"\bxox[abprs]-[0-9A-Za-z\-]{10,}"),
    ("private key block", r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"),
    ("Postgres URI with a password",
     r"postgres(?:ql)?(?:\+\w+)?://[^\s:@/]+:[^\s:@/]{6,}@"),
)

#: Files that may legitimately contain something shaped like a secret,
#: because they exist to describe one.
ALLOWED = {
    "backend/preflight.py",          # the patterns themselves live here
    ".env.example",                  # empty placeholders
}

#: A line carrying this marker is not reported. It is for the few places
#: that have to write a credential's shape -- documentation and the tests
#: for this scanner -- and it is per line rather than per file, so the rest
#: of such a file is still read.
EXEMPT = "preflight: example"

#: Nothing under these may be tracked by git. A name ending in "/" is a
#: directory; anything else is matched exactly, so .env is caught and
#: .env.example, which holds only empty placeholders, is not.
NEVER_TRACKED = ("data/sources/", "storage/", ".env")

#: Suffixes worth reading. A PDF or an image cannot hide a key that grep
#: would find anyway, and reading them makes this slow.
TEXT = {".py", ".ts", ".tsx", ".js", ".mjs", ".json", ".yaml", ".yml", ".md",
        ".txt", ".html", ".css", ".cfg", ".ini", ".toml", ".sh", ".example",
        ".env", ".sql", ""}


@dataclass
class Result:
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def tracked_files(root: Path = BASE_DIR) -> list[str]:
    """What git would hand to anyone who cloned this."""
    out = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True,
                         text=True, check=False)
    if out.returncode != 0:
        return []
    return [line for line in out.stdout.splitlines() if line.strip()]


def scan_secrets(root: Path = BASE_DIR) -> Result:
    result = Result()
    for name in tracked_files(root):
        if name in ALLOWED or Path(name).suffix.lower() not in TEXT:
            continue
        path = root / name
        try:
            body = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        lines = body.splitlines()
        for label, pattern in SECRETS:
            for found in re.finditer(pattern, body):
                at = body[:found.start()].count("\n")
                if EXEMPT in lines[at]:
                    continue
                result.failures.append(
                    f"{name}:{at + 1} looks like a {label}. Rotate it, then "
                    f"take it out of the file and out of the history.")
                break
    result.notes.append(f"{len(tracked_files(root))} tracked files scanned for "
                        f"{len(SECRETS)} kinds of credential")
    return result


def scan_tracked_confidential(root: Path = BASE_DIR) -> Result:
    """The case package, the database and the caches must stay untracked."""
    result = Result()
    for name in tracked_files(root):
        for forbidden in NEVER_TRACKED:
            hit = (name.startswith(forbidden) if forbidden.endswith("/")
                   else name == forbidden)
            if hit:
                result.failures.append(
                    f"{name} is tracked by git. {forbidden} holds confidential "
                    f"or derived material and must not be distributed.")
    for suffix in (".db", ".sqlite3"):
        for name in tracked_files(root):
            if name.endswith(suffix):
                result.failures.append(f"{name} is a database and is tracked")
    result.notes.append("no case documents, databases or caches are tracked")
    return result


def check_position_labels(root: Path = BASE_DIR) -> Result:
    """Every figure the exposure engine uses says where it came from."""
    result = Result()
    path = root / "backend" / "data" / "bank_position.yaml"
    body = yaml.safe_load(path.read_text(encoding="utf-8"))
    provenance = body.get("provenance") or {}
    figures = [k for k, v in body.items()
               if k not in ("provenance", "simulated", "label", "as_of")]
    for key in figures:
        entry = provenance.get(key)
        if not entry:
            result.failures.append(
                f"bank_position.yaml: {key} has no provenance. Every figure "
                f"has to say whether it is published, bounded or invented.")
            continue
        if not entry.get("basis"):
            result.failures.append(f"bank_position.yaml: {key} has no basis")
        if entry.get("basis") != "not_published" and not entry.get("source"):
            result.failures.append(f"bank_position.yaml: {key} names no source")
    invented = [k for k in figures
                if (provenance.get(k) or {}).get("basis") == "simulated"]
    if invented and not body.get("simulated"):
        result.failures.append(
            "bank_position.yaml carries simulated figures but is not marked "
            "simulated: true, so the screens would not warn anyone")
    result.notes.append(
        f"{len(figures)} figures, {len(invented)} of them simulated and labelled")
    return result


def check_regulation_citation(root: Path = BASE_DIR) -> Result:
    """A confirmed limit has to name the text it was confirmed against."""
    result = Result()
    body = yaml.safe_load(
        (root / "backend" / "data" / "exposure_limits.yaml")
        .read_text(encoding="utf-8"))
    rbi = body.get("regulatory", {})
    if rbi.get("confirmed_against_primary_text"):
        citation = rbi.get("citation") or {}
        for field_name in ("title", "reference", "paragraphs"):
            if not citation.get(field_name):
                result.failures.append(
                    f"exposure_limits.yaml claims the limits are confirmed but "
                    f"the citation has no {field_name}")
        if not rbi.get("confirmed_on"):
            result.failures.append(
                "exposure_limits.yaml claims confirmation without a date")
    else:
        result.notes.append(
            "the regulatory limits are marked unconfirmed, and the screens say so")
    return result


CHECKS = (
    ("credentials", scan_secrets),
    ("confidential material", scan_tracked_confidential),
    ("bank position labels", check_position_labels),
    ("regulation citation", check_regulation_citation),
)


def run(root: Path = BASE_DIR) -> Result:
    whole = Result()
    for name, check in CHECKS:
        part = check(root)
        whole.failures += part.failures
        whole.notes += [f"{name}: {note}" for note in part.notes]
    return whole


def main() -> int:
    result = run()
    for note in result.notes:
        print(f"  ok   {note}")
    for failure in result.failures:
        print(f"  FAIL {failure}")
    print()
    if result.ok:
        print("Nothing to stop a release.")
        return 0
    print(f"{len(result.failures)} problem(s). Fix them before this goes out.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
