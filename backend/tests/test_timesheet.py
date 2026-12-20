"""Recording a manual timing, and refusing to record one that is not real.

Productivity is the one measure the system cannot take for itself, so the
tool that records it matters more than most: a wrong number here is not a bug
in a calculation, it is a false claim about people. These tests hold it to
two rules -- write down what was actually timed, and never mark the baseline
measured without a timing and somebody's name against it.
"""

from __future__ import annotations

import pytest
import yaml

from backend import timesheet

SHEET = """\
# A comment that must survive every edit, because it says why the
# number is here and what it covers.
measured: false

timed_by: ""
timed_on: ""

scope: >-
  A first draft of one IC Note section.

tasks:
  - task: "Locate and key the critical fields"
    minutes: null
    note: ""
  - task: "Check each figure against its page"
    minutes: null
    note: ""

caveats: []
"""


@pytest.fixture
def sheet(tmp_path, monkeypatch):
    path = tmp_path / "manual_baseline.yaml"
    path.write_text(SHEET, encoding="utf-8")
    monkeypatch.setattr(timesheet, "BASELINE", path)
    monkeypatch.setattr("backend.services.scorecard.BASELINE", path)
    monkeypatch.setattr("backend.services.scorecard.settings.storage_dir",
                        str(tmp_path / "nowhere"))
    return path


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


class TestRecordingATiming:
    def test_a_timing_is_written_against_the_right_task(self, sheet):
        assert timesheet.main(["set", "2", "19"]) == 0
        tasks = load(sheet)["tasks"]
        assert tasks[0]["minutes"] is None
        assert tasks[1]["minutes"] == 19

    def test_the_comments_survive(self, sheet):
        timesheet.main(["set", "1", "34"])
        assert "because it says why the" in sheet.read_text(encoding="utf-8")

    def test_who_timed_it_is_recorded(self, sheet):
        timesheet.main(["who", "A Nair", "--on", "2026-12-21"])
        got = load(sheet)
        assert got["timed_by"] == "A Nair" and got["timed_on"] == "2026-12-21"

    def test_a_task_that_does_not_exist_is_refused(self, sheet):
        with pytest.raises(SystemExit):
            timesheet.main(["set", "9", "10"])


class TestWhatItRefusesToRecord:
    """The file is evidence. These are the ways it must not be filled in."""

    def test_a_zero_timing_is_not_a_measurement(self, sheet):
        assert timesheet.main(["set", "1", "0"]) == 1
        assert load(sheet)["tasks"][0]["minutes"] is None

    def test_an_empty_sheet_cannot_be_marked_measured(self, sheet):
        assert timesheet.main(["done"]) == 1
        assert load(sheet)["measured"] is False

    def test_a_timing_nobody_owns_cannot_be_marked_measured(self, sheet):
        timesheet.main(["set", "1", "34"])
        assert timesheet.main(["done"]) == 1
        assert load(sheet)["measured"] is False

    def test_a_named_timing_can_be(self, sheet):
        timesheet.main(["set", "1", "34"])
        timesheet.main(["who", "A Nair"])
        assert timesheet.main(["done"]) == 0
        got = load(sheet)
        assert got["measured"] is True and got["timed_by"] == "A Nair"


class TestTheSheetAsShipped:
    """What a reader finds in the repository, before anybody times anything."""

    def test_no_timing_is_recorded_and_none_is_claimed(self):
        from backend.services.scorecard import _minutes, manual_baseline

        baseline = manual_baseline()
        assert baseline.get("measured") is False
        total = sum(_minutes(t.get("minutes"))
                    for t in baseline.get("tasks") or [])
        assert total == 0, (
            "a timing is recorded in the repository; if it is real, say who "
            "took it, and if it is not, it must not be there")

    def test_the_tasks_describe_the_scope_the_system_covers(self):
        from backend.services.scorecard import manual_baseline

        tasks = manual_baseline().get("tasks") or []
        assert len(tasks) >= 4
        assert all(t.get("minutes") is None for t in tasks)
