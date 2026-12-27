"""Whether a desk monitor in standby is woken by a helper that did not send it there, for the
`desk-replaced` check.

The helper (`DeskBlank`) sends the desk monitors to standby over DDC/CI, and only a command from
it wakes them. A deploy ends the helper without letting it close; until 2026-12-25 the next one
did not know of the standby. From the helper's log:

    woken_after_replacement = <standbys the helper was replaced in, then woken, every monitor
                               that was in standby having answered that it is on>
    left_dark_after_replacement = <standbys the helper was replaced in that the next helper did
                                   not know of, or with no such answer from every monitor within
                                   SETTLE of somebody coming back>

    python desk_replaced.py report <helper log dir>

"desk monitor back on" is no proof after a standby of every monitor: the helper writes it once
those that answered read on, so one Dell dark and silent passed (the checker, 2026-12-25). What
counts then is the line after it, with each monitor's own state. After a standby of the second
Dell alone it is proof, since no other monitor is asked.

Somebody is back when Windows lights the displays for their input or, where the TV held the
displays on and Windows has nothing to light, when the helper starts a wake.

Counted by when somebody came back, from the first start of the helper that this PC's last clean
install put in place (`replaced_at`). DEVKIT_ACCEPTANCE_SINCE is when that install finished, its
tests included: on 2026-12-27 that was 4.5 min after the helper was replaced, and the owner had come
back 90 s after the replacement. The standby itself is from before it. Only a standby ordered by
a helper that remembers it counts, known by the line it writes as it starts: the last helper
without the fix left nothing for the first with it to read. Stdlib only, as devkit runs it with
the machine's Python.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

HELPER = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) +\w+ +helper\[(\d+)\] (.*)$")
# The messages below must match helper/TvShell.cs (tests/test_desk_replaced_check.py reads it).
REMEMBERS = "desk monitors in standby from the helper before this one: "
FORGOT = "none"
STANDBY = "monitor to standby"  # one desk monitor ahead of Windows, or every one
STANDBY_ALL = "desk idle and the displays held on -> desk monitor to standby"
WAKING = "input or media at the desk -> waking the desk monitors in standby"
WOKEN = "input or media at the desk -> desk monitor back on"
EACH_AFTER_WAKE = "desk monitors after the wake: "
WOKEN_FIRST = "sleep -> desk monitor woken first"
CLOSING = "helper closing ("  # an orderly end wakes them itself
STARTED = re.compile(r"^helper started: .* built (\d{4}-\d\d-\d\d \d\d:\d\d);")
LIT = re.compile(r"^displays lit again -> .*\(last input (\d+) s ago,")
POWER = re.compile(r"\w+=(-?\d+)(?:,|$)")
ON = 1  # VCP 0xD6
MONITORS = 2  # the two Dells
SOMEBODY = 60  # seconds since the last input, at most, when a person lit the displays
SETTLE = timedelta(seconds=60)  # a Dell has held a wake for 20 s


def events(lines: Iterable[str]) -> list[tuple[datetime, str, str]]:
    """`(time, pid, message)` of each tray-helper line, in the log's order. Pure."""
    found = []
    for line in lines:
        match = HELPER.match(line.rstrip("\n"))
        if match:
            when = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f")
            found.append((when, match.group(2), match.group(3)))
    return found


class Standby:
    """The standby not known to have ended, and what became of those a helper was replaced in."""

    def __init__(self, since: datetime) -> None:
        self.since = since
        self.woken = self.dark = 0
        self.remembering: set[str] = set()
        self.clear()

    def clear(self) -> None:
        self.by: str | None = None  # the helper that ordered it
        self.all = False  # every desk monitor, not the second alone
        # A wake owed by another helper since then: somebody came back, or it said it was done.
        self.back: datetime | None = None

    def end(self, when: datetime, woken: bool) -> None:
        if when >= self.since:
            self.woken += woken
            self.dark += not woken
        self.clear()

    def overdue(self, now: datetime) -> None:
        if self.back is not None and now - self.back > SETTLE:
            self.end(self.back, woken=False)

    def started(self, when: datetime, pid: str, took_over: str) -> None:
        """A helper starting, with the standby it says it took over."""
        self.remembering.add(pid)
        if self.by not in (None, pid) and took_over == FORGOT:
            self.end(when, woken=False)

    def ordered(self, pid: str, message: str) -> None:
        # a later stage of a standby taken over is still the one taken over
        if self.by is None and pid in self.remembering:
            self.by = pid
        self.all = self.all or message == STANDBY_ALL

    def answered(self, when: datetime, each: str) -> None:
        """Every monitor's own state after the wake of them all."""
        powers = [int(power) for power in POWER.findall(each)]
        if any(power != ON for power in powers):
            self.end(when, woken=False)
        elif len(powers) >= MONITORS:
            self.end(when, woken=True)
        else:
            self.clear()  # a monitor not even listed: nothing shown either way

    def replaced(self, when: datetime, message: str) -> None:
        """A line of the helper that took the standby over."""
        lit = LIT.match(message)
        if message == WOKEN:
            if self.all:
                self.back = when  # each monitor's own answer is still to come
            else:
                self.end(when, woken=True)
        elif message.startswith(EACH_AFTER_WAKE):
            self.answered(when, message.removeprefix(EACH_AFTER_WAKE))
        elif message == WAKING or (lit and int(lit.group(1)) <= SOMEBODY):
            self.back = self.back or when

    def read(self, when: datetime, pid: str, message: str) -> None:
        self.overdue(when)
        if message.startswith(REMEMBERS):
            self.started(when, pid, message.removeprefix(REMEMBERS))
        elif message.endswith(STANDBY):
            self.ordered(pid, message)
        elif message == WOKEN_FIRST or message.startswith(CLOSING):
            self.clear()
        elif self.by == pid:
            if message == WOKEN:
                self.clear()
        elif self.by is not None:
            self.replaced(when, message)


def replaced_at(found: list[tuple[datetime, str, str]], installed: datetime) -> datetime:
    """When the helper running at `installed`, the end of an install, first started: its build may
    have been started again since, by a restart of the PC say. `installed` when the log no longer
    has that start. Pure."""
    starts = [
        (when, build.group(1))
        for when, _, message in found
        if when <= installed and (build := STARTED.match(message))
    ]
    if not starts:
        return installed
    running = max(starts)[1]
    return min(when for when, build in starts if build == running)


def measure(lines: Iterable[str], installed: datetime, now: datetime) -> dict[str, int]:
    """Both readings, by name. Pure."""
    found = events(lines)
    standby = Standby(replaced_at(found, installed))
    for when, pid, message in found:
        standby.read(when, pid, message)
    standby.overdue(now)
    return {
        "woken_after_replacement": standby.woken,
        "left_dark_after_replacement": standby.dark,
    }


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("log_dir", type=Path)
    args = parser.parse_args(argv)
    since = os.environ.get("DEVKIT_ACCEPTANCE_SINCE")
    installed = datetime.fromisoformat(since) if since else datetime.min
    lines = _read(args.log_dir / "tvshell.old.log") + _read(args.log_dir / "tvshell.log")
    for name, value in measure(lines, installed, datetime.now()).items():
        print(f"{name} = {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
