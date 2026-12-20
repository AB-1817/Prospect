"""A stopwatch for the one measurement the system cannot take for itself.

The rubric asks for a reduction in first-draft preparation time. The machine
half of that ratio is measured from the run's own audit trail. The human half
is a measurement of a person, and nobody has ever recorded one here, so
Productivity reports "not measured" rather than a guess.

This exists to make recording one cheap. It times a task while you do it and
writes the minutes into data/manual_baseline.yaml, keeping the file's comments
intact so the next reader still sees why the number is there and what it
covers. It will not mark the baseline measured until at least one task has a
real timing against it.

    python -m backend.timesheet              # the tasks, and what is recorded
    python -m backend.timesheet time 1       # stopwatch: Enter starts, Enter stops
    python -m backend.timesheet set 1 34     # or just write 34 minutes in
    python -m backend.timesheet who "A Nair" # who timed it, and when
    python -m backend.timesheet done         # mark the baseline measured

Time the same scope the system covers, and include the reading and the
checking, not only the typing. A timing that flatters the system is worth
less than no timing at all: it is the first number a reviewer will test.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
BASELINE = BASE_DIR / "backend" / "data" / "manual_baseline.yaml"


def _read() -> list[str]:
    return BASELINE.read_text(encoding="utf-8").splitlines()


def _write(lines: list[str]) -> None:
    BASELINE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _tasks(lines: list[str]) -> list[tuple[int, str, str]]:
    """Each task: the line its `minutes:` sits on, its name, its value."""
    out, name = [], None
    for i, line in enumerate(lines):
        task = re.match(r"\s*-\s*task:\s*\"?(.*?)\"?\s*$", line)
        if task:
            name = task.group(1)
            continue
        got = re.match(r"(\s*)minutes:\s*(.*?)\s*$", line)
        if got and name is not None:
            out.append((i, name, got.group(2)))
            name = None
    return out


def _set_minutes(index: int, minutes: float) -> str:
    lines = _read()
    tasks = _tasks(lines)
    if not 1 <= index <= len(tasks):
        raise SystemExit(f"there is no task {index}; there are {len(tasks)}")
    at, name, _ = tasks[index - 1]
    indent = re.match(r"(\s*)", lines[at]).group(1)
    lines[at] = f"{indent}minutes: {minutes:g}"
    _write(lines)
    return name


def _set_scalar(key: str, value: str) -> None:
    lines = _read()
    for i, line in enumerate(lines):
        if re.match(rf"{key}:\s", line) or re.match(rf"{key}:\s*$", line):
            lines[i] = f'{key}: "{value}"' if value else f'{key}: ""'
            _write(lines)
            return
    raise SystemExit(f"{key} is not in {BASELINE.name}")


def _show() -> int:
    from backend.services.scorecard import _minutes, manual_baseline

    baseline = manual_baseline()
    tasks = _tasks(_read())
    total = sum(_minutes(t.get("minutes")) for t in baseline.get("tasks") or [])
    print(f"{BASELINE}\n")
    for n, (_, name, value) in enumerate(tasks, 1):
        got = value not in ("null", "", "~")
        mark = f"{value:>5} min" if got else "    -    "
        print(f"  {n}. {mark}  {name[:86]}")
    who = baseline.get("timed_by") or "nobody yet"
    when = baseline.get("timed_on") or "no date"
    print(f"\n  timed by: {who}, on {when}")
    print(f"  recorded: {total:g} minutes across "
          f"{sum(1 for _, _, v in tasks if v not in ('null', '', '~'))} "
          f"of {len(tasks)} tasks")
    print(f"  measured: {bool(baseline.get('measured'))}")
    if not baseline.get("measured"):
        print("\n  Productivity reports \"not measured\" until `done` is run,")
        print("  and `done` needs at least one real timing.")
    return 0


def _time(index: int) -> int:
    tasks = _tasks(_read())
    if not 1 <= index <= len(tasks):
        raise SystemExit(f"there is no task {index}; there are {len(tasks)}")
    name = tasks[index - 1][1]
    print(f"\nTask {index}: {name}\n")
    print("Include the reading and the checking, not only the typing.")
    input("Press Enter to start, and Enter again when the task is done. ")
    started = time.monotonic()
    print("  running... ", end="", flush=True)
    try:
        input()
    except KeyboardInterrupt:
        print("\nabandoned; nothing was recorded.")
        return 1
    minutes = (time.monotonic() - started) / 60
    if minutes < 0.5:
        print(f"\n{minutes * 60:.0f} seconds is not a timing of this task. "
              f"Nothing was recorded.")
        return 1
    _set_minutes(index, round(minutes, 1))
    print(f"\nRecorded {minutes:.1f} minutes against task {index}.")
    print("Run `python -m backend.timesheet` to see the sheet.")
    return 0


def _done() -> int:
    from backend.services.scorecard import _minutes, manual_baseline

    total = sum(_minutes(t.get("minutes"))
                for t in manual_baseline().get("tasks") or [])
    if total <= 0:
        print("No task has a timing yet, so there is nothing to mark measured.")
        print("A baseline of zero would be a claim, not a measurement.")
        return 1
    if not (manual_baseline().get("timed_by") or "").strip():
        print("Record who timed it first: python -m backend.timesheet who \"name\"")
        print("A timing nobody will own is not evidence.")
        return 1
    lines = _read()
    for i, line in enumerate(lines):
        if re.match(r"measured:\s", line):
            lines[i] = "measured: true"
            _write(lines)
            break
    print(f"Marked measured: {total:g} minutes recorded by hand.")
    print("\nProductivity still needs a run that actually read the documents.")
    print("A seeded run replays the annotations, and its elapsed time is the")
    print("time to replay them, so the scorecard will hold the comparison.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.timesheet",
        description="Record how long the same work takes a person.")
    sub = parser.add_subparsers(dest="command")
    stopwatch = sub.add_parser("time", help="stopwatch one task")
    stopwatch.add_argument("task", type=int)
    write = sub.add_parser("set", help="write a timing in directly")
    write.add_argument("task", type=int)
    write.add_argument("minutes", type=float)
    owner = sub.add_parser("who", help="who timed it, and when")
    owner.add_argument("name")
    owner.add_argument("--on", default=date.today().isoformat())
    sub.add_parser("done", help="mark the baseline measured")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.command == "time":
        return _time(args.task)
    if args.command == "set":
        if args.minutes <= 0:
            print("A timing of zero is not a measurement.")
            return 1
        name = _set_minutes(args.task, args.minutes)
        print(f"Recorded {args.minutes:g} minutes against: {name}")
        return 0
    if args.command == "who":
        _set_scalar("timed_by", args.name)
        _set_scalar("timed_on", args.on)
        print(f"Timed by {args.name} on {args.on}.")
        return 0
    if args.command == "done":
        return _done()
    return _show()


if __name__ == "__main__":
    raise SystemExit(main())
