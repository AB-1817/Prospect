"""Checks to run before anything leaves this machine.

    python -m backend.preflight

Three questions, asked of the files git would actually distribute:

1. Is there a credential in them?
2. Is any of the supplied case package, the local database or the OCR cache
   tracked, when every one of those is either confidential or derived from a
   confidential document?

   The cache and the secrets are never allowed, whatever any file says. The
   case package and the database may be tracked where `distribution.yaml`
   records that decision, which the owner has made for this private
   repository; then they are reported as warnings on every run, and the
   condition the decision rests on -- that the repository is private -- is
   verified against GitHub rather than taken on trust. A repository flipped to
   public with the package in its history fails hard, because at that point
   deleting the files is not enough.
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

#: Nothing under these may be tracked by git, and no file can authorise them.
#: storage/ holds live account passwords and a second copy of every ingested
#: document; .env holds the API keys. A name ending in "/" is a directory;
#: anything else is matched exactly, so .env is caught and .env.example, which
#: holds only empty placeholders, is not.
NEVER_TRACKED = ("storage/", ".env")

#: Tracking these is a failure unless distribution.yaml authorises it, and a
#: warning on every run when it does. They are confidential or derived from a
#: confidential document, so the default is no; but a private repository that
#: has to be runnable from a clone is a real case, and the way to allow it is
#: a recorded decision, not a quietly deleted check.
AUTHORISABLE = ("data/sources/", "data/issuers/")

#: The file that records that decision.
DISTRIBUTION = "distribution.yaml"

#: Suffixes worth reading. A PDF or an image cannot hide a key that grep
#: would find anyway, and reading them makes this slow.
TEXT = {".py", ".ts", ".tsx", ".js", ".mjs", ".json", ".yaml", ".yml", ".md",
        ".txt", ".html", ".css", ".cfg", ".ini", ".toml", ".sh", ".example",
        ".env", ".sql", ""}


@dataclass
class Result:
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: Something that is true, was decided deliberately, and should be said
    #: out loud on every run without stopping a release. A warning that
    #: disappears once somebody gets used to it is not worth having, so these
    #: are printed every time, above the notes.
    warnings: list[str] = field(default_factory=list)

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


def authorisation(root: Path = BASE_DIR) -> dict | None:
    """The recorded decision to track the case package, if there is one."""
    path = root / DISTRIBUTION
    if not path.exists():
        return None
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None


def remote_is_public(root: Path = BASE_DIR) -> bool | None:
    """Whether the remote is public. None when it cannot be determined.

    Asked of GitHub rather than of a file, because the file states what
    somebody intended and this states what is actually the case. A repository
    flipped to public with the package in its history is the failure this whole
    check exists to prevent, and it is the one no amount of local care can
    detect on its own.
    """
    try:
        out = subprocess.run(
            ["gh", "repo", "view", "--json", "visibility", "-q", ".visibility"],
            cwd=root, capture_output=True, text=True, check=False)
    except OSError:
        # The GitHub CLI is not installed, or cannot be run. That is "cannot be
        # determined", which the caller already treats as not proof of privacy
        # -- it must not be an exception out of the check that gates a release.
        return None
    if out.returncode != 0:
        return None
    answer = out.stdout.strip().upper()
    if answer in {"PUBLIC", "PRIVATE", "INTERNAL"}:
        return answer == "PUBLIC"
    return None


def scan_tracked_confidential(root: Path = BASE_DIR) -> Result:
    """The caches and the secrets must stay untracked; the case package may be
    tracked only where `distribution.yaml` records that decision."""
    result = Result()
    tracked = tracked_files(root)

    for name in tracked:
        for forbidden in NEVER_TRACKED:
            hit = (name.startswith(forbidden) if forbidden.endswith("/")
                   else name == forbidden)
            if hit:
                result.failures.append(
                    f"{name} is tracked by git. {forbidden} holds live "
                    f"credentials or derived material and must not be "
                    f"distributed. No file can authorise this.")

    documents = [n for n in tracked
                 if any(n.startswith(p) for p in AUTHORISABLE)]
    databases = [n for n in tracked if n.endswith((".db", ".sqlite3"))]
    if not documents and not databases:
        result.notes.append("no case documents, databases or caches are tracked")
        return result

    decision = authorisation(root)
    if decision is None or not (decision.get("case_package_tracked")
                                or decision.get("database_tracked")):
        for name in documents:
            result.failures.append(
                f"{name} is tracked by git and nothing authorises it. The case "
                f"package is confidential by default; record the decision in "
                f"{DISTRIBUTION} or take the file out of the history.")
        for name in databases:
            result.failures.append(
                f"{name} is a database and is tracked, with nothing in "
                f"{DISTRIBUTION} authorising it.")
        return result

    # Authorised. The decision rests on the repository being private, so that
    # is the thing to verify rather than restate.
    stated = str(decision.get("repository_visibility", "")).lower()
    if stated != "private":
        result.failures.append(
            f"{DISTRIBUTION} authorises tracking the case package but gives "
            f"its visibility as {stated or 'nothing'}. The authorisation "
            f"rests on the repository being private.")
    public = remote_is_public(root)
    if public is True:
        result.failures.append(
            "THE REMOTE IS PUBLIC and the case package is in its history. "
            "Deleting the files now does not remove them: strip them with "
            "git filter-repo and force push, and treat every existing clone "
            "as compromised.")
    elif public is None:
        result.warnings.append(
            "the remote's visibility could not be checked (gh is not "
            "available or not signed in), so the private-repository condition "
            "this authorisation rests on is unverified")

    if documents:
        result.warnings.append(
            f"{len(documents)} case document(s) are tracked, including the "
            f"confidential policy extract, by the decision recorded in "
            f"{DISTRIBUTION} on {decision.get('decided_on', 'an unstated date')}. "
            f"If this repository is ever made public, see its "
            f"`if_made_public` note first.")
    if databases:
        result.warnings.append(
            f"{', '.join(databases)} tracked: it carries the ingested text of "
            f"the confidential documents, and as a binary it conflicts rather "
            f"than merges.")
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
        whole.warnings += [f"{name}: {warning}" for warning in part.warnings]
        whole.notes += [f"{name}: {note}" for note in part.notes]
    return whole


def main() -> int:
    result = run()
    for note in result.notes:
        print(f"  ok   {note}")
    for warning in result.warnings:
        print(f"  NOTE {warning}")
    for failure in result.failures:
        print(f"  FAIL {failure}")
    print()
    if result.ok:
        if result.warnings:
            # Said rather than implied: a release is allowed, and something
            # about it was a deliberate choice somebody should still see.
            print(f"Nothing to stop a release. {len(result.warnings)} thing(s) "
                  f"above are deliberate and worth reading anyway.")
        else:
            print("Nothing to stop a release.")
        return 0
    print(f"{len(result.failures)} problem(s). Fix them before this goes out.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
