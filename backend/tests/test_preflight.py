"""The checks that run before anything leaves this machine.

Two kinds of test. The first proves the detector fires on credentials shaped
like the ones providers actually issue -- a scanner that has never caught
anything is indistinguishable from one that cannot. The second runs the real
checks against this repository, so a key committed by accident fails the
build rather than waiting to be noticed.
"""

from __future__ import annotations

import re
import subprocess

import pytest

from backend import preflight
from backend.config import BASE_DIR

#: Shaped like the real thing, and all invalid: these are not keys.
PLANTED = [
    ("Google API key", "GEMINI_API_KEY=AIza" + "0bcdefghij" * 3 + "klmno"),  # preflight: example
    ("Google OAuth/AQ token", "token = 'AQ.Ab8" + "Xy9z" * 10 + "'"),  # preflight: example
    ("Groq API key", "GROQ_API_KEY=gsk_" + "a1B2c3D4e5" * 4 + "fghij"),  # preflight: example
    ("OpenAI API key", "key: sk-" + "AbCdEf0123" * 4),  # preflight: example
    ("AWS access key id", "aws = AKIAIOSFODNN7EXAMPLE"),  # preflight: example
    ("private key block", "-----BEGIN RSA PRIVATE" + " KEY-----"),  # preflight: example
    ("Postgres URI with a password",
     "DATABASE_URL=postgresql+psycopg2://admin:hunter2secret@db.example.com:5432/x"),  # preflight: example
]


@pytest.mark.parametrize("label,text", PLANTED, ids=[p[0] for p in PLANTED])
def test_the_scanner_recognises_a_credential(label, text):
    hits = [name for name, pattern in preflight.SECRETS if re.search(pattern, text)]
    assert label in hits, f"{label} was not recognised in {text[:40]!r}"


@pytest.mark.parametrize("text", [
    "GEMINI_API_KEY=",
    "GEMINI_API_KEY=your_key_here",
    "# put the key in .env, never in source",
    "secret_key_name = 'GROQ_API_KEY'",
    "DATABASE_URL=sqlite:///./prospect.db",
    "postgresql://postgres@localhost:5432/prospect",
])
def test_the_scanner_leaves_ordinary_text_alone(text):
    """A rule that fires on the word "key" is a rule people learn to ignore."""
    assert not [n for n, p in preflight.SECRETS if re.search(p, text)], text


def test_the_marker_only_exempts_its_own_line(tmp_path):
    """A file documenting a key shape is still read for the rest of it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "notes.md").write_text(
        "a groq key looks like gsk_" + "a1B2c3D4e5" * 4 + "  <!-- preflight: example -->\n"
        "AKIAIOSFODNN7EXAMPLE\n", encoding="utf-8")  # preflight: example
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)

    failures = preflight.scan_secrets(repo).failures
    assert len(failures) == 1 and "AWS" in failures[0]


def test_a_planted_key_in_a_tracked_file_is_caught(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "backend").mkdir(parents=True)
    (repo / "backend" / "settings.py").write_text(
        "GROQ_API_KEY = 'gsk_" + "a1B2c3D4e5" * 4 + "fghij'\n", encoding="utf-8")  # preflight: example
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)

    result = preflight.scan_secrets(repo)
    assert not result.ok
    assert "Groq API key" in result.failures[0]
    assert "Rotate it" in result.failures[0]


def test_an_untracked_file_is_not_scanned(tmp_path):
    """.env is the file the key is supposed to live in."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".env").write_text("GROQ_API_KEY=gsk_" + "a1B2c3D4e5" * 4,  # preflight: example
                               encoding="utf-8")
    assert preflight.scan_secrets(repo).ok


def test_the_case_package_must_not_be_tracked(tmp_path):
    repo = tmp_path / "repo"
    (repo / "data" / "sources").mkdir(parents=True)
    (repo / "data" / "sources" / "rhp.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-Af"], cwd=repo, check=True)

    result = preflight.scan_tracked_confidential(repo)
    assert not result.ok and "data/sources/" in result.failures[0]


def test_env_example_is_allowed_but_env_is_not(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".env.example").write_text("GEMINI_API_KEY=\n", encoding="utf-8")
    subprocess.run(["git", "add", "-Af", ".env.example"], cwd=repo, check=True)
    assert preflight.scan_tracked_confidential(repo).ok

    (repo / ".env").write_text("GEMINI_API_KEY=x\n", encoding="utf-8")
    subprocess.run(["git", "add", "-Af", ".env"], cwd=repo, check=True)
    assert not preflight.scan_tracked_confidential(repo).ok


def test_every_bank_figure_says_where_it_came_from():
    assert preflight.check_position_labels(BASE_DIR).ok


def test_a_confirmed_limit_names_the_text_it_was_confirmed_against():
    assert preflight.check_regulation_citation(BASE_DIR).ok


def test_this_repository_is_safe_to_release():
    """The real check, over the real tree. This is the one that matters."""
    result = preflight.run(BASE_DIR)
    assert result.ok, "\n".join(result.failures)


def _repo_with_the_package(tmp_path, authorisation: str | None):
    """A repository tracking a case document, optionally with a decision."""
    repo = tmp_path / "repo"
    (repo / "data" / "sources" / "03_Redacted_Internal_Data").mkdir(parents=True)
    (repo / "data" / "sources" / "03_Redacted_Internal_Data" / "policy.txt").write_text(
        "an internal limit", encoding="utf-8")
    (repo / "prospect.db").write_text("not really a database", encoding="utf-8")
    if authorisation is not None:
        (repo / "distribution.yaml").write_text(authorisation, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-Af"], cwd=repo, check=True)
    return repo


AUTHORISED = """
case_package_tracked: true
database_tracked: true
repository_visibility: private
decided_on: "2026-12-20"
"""


class TestTrackingTheCasePackage:
    """Confidential by default; allowed only by a decision that is recorded,
    attributable and re-stated on every run."""

    def test_without_a_decision_it_is_a_failure(self, tmp_path):
        result = preflight.scan_tracked_confidential(
            _repo_with_the_package(tmp_path, None))
        assert not result.ok
        assert any("nothing authorises it" in f for f in result.failures)
        assert any("prospect.db" in f for f in result.failures)

    def test_a_recorded_decision_allows_it_and_says_so_every_time(self, tmp_path):
        result = preflight.scan_tracked_confidential(
            _repo_with_the_package(tmp_path, AUTHORISED))
        assert result.ok, result.failures
        assert any("case document(s) are tracked" in w for w in result.warnings)
        assert any("prospect.db" in w for w in result.warnings)
        assert any("2026-12-20" in w for w in result.warnings)

    def test_a_warning_is_not_silence(self, tmp_path):
        """A release is allowed to proceed, and the thing it proceeds with is
        named. A check that passes quietly here would be worse than no check."""
        result = preflight.scan_tracked_confidential(
            _repo_with_the_package(tmp_path, AUTHORISED))
        assert result.warnings, "passing silently is the failure mode"

    def test_the_decision_must_rest_on_a_private_repository(self, tmp_path):
        result = preflight.scan_tracked_confidential(
            _repo_with_the_package(tmp_path, AUTHORISED.replace(
                "repository_visibility: private",
                "repository_visibility: public")))
        assert not result.ok
        assert any("rests on the repository being private" in f
                   for f in result.failures)

    def test_an_unverifiable_visibility_is_said_rather_than_assumed(self, tmp_path):
        """The temporary repository has no GitHub remote, so the condition
        cannot be checked. That is reported, not treated as satisfied."""
        result = preflight.scan_tracked_confidential(
            _repo_with_the_package(tmp_path, AUTHORISED))
        assert any("could not be checked" in w for w in result.warnings)

    def test_a_public_remote_fails_however_the_file_reads(self, tmp_path, monkeypatch):
        monkeypatch.setattr(preflight, "remote_is_public", lambda root: True)
        result = preflight.scan_tracked_confidential(
            _repo_with_the_package(tmp_path, AUTHORISED))
        assert not result.ok
        assert any("THE REMOTE IS PUBLIC" in f for f in result.failures)
        assert any("filter-repo" in f for f in result.failures)

    def test_the_cache_cannot_be_authorised(self, tmp_path):
        """storage/ holds live account passwords. No reason to distribute it
        exists, so no file may say otherwise."""
        repo = tmp_path / "repo"
        (repo / "storage").mkdir(parents=True)
        (repo / "storage" / "demo_credentials.txt").write_text(
            "reviewer hunter2", encoding="utf-8")
        (repo / "distribution.yaml").write_text(AUTHORISED, encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "add", "-Af"], cwd=repo, check=True)

        result = preflight.scan_tracked_confidential(repo)
        assert not result.ok
        assert any("No file can authorise this" in f for f in result.failures)

    def test_the_env_file_cannot_be_authorised(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / ".env").write_text("GROQ_API_KEY=x\n", encoding="utf-8")
        (repo / "distribution.yaml").write_text(AUTHORISED, encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "add", "-Af"], cwd=repo, check=True)
        assert not preflight.scan_tracked_confidential(repo).ok

    def test_a_malformed_decision_file_is_no_decision(self, tmp_path):
        result = preflight.scan_tracked_confidential(
            _repo_with_the_package(tmp_path, "case_package_tracked: [unclosed"))
        assert not result.ok

    def test_this_repository_passes_with_its_decision_on_record(self):
        result = preflight.scan_tracked_confidential(BASE_DIR)
        assert result.ok, result.failures
