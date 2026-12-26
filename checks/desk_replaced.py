"""Whether a desk monitor in standby is woken by a helper that did not send it there, for the
`desk-replaced` check.

The helper (`DeskBlank`) sends the desk monitors to standby over DDC/CI, and only a command from
it wakes them. A deploy ends the helper without letting it close; until 2026-12-25 the next one
did not know of the standby. From the helper's log:

    woken_after_replacement = <standbys the helper was replaced in, then woken: the wake counts
                               in the log only once the monitors read back as on>
    left_dark_after_replacement = <standbys the helper was replaced in, with no such wake within
                                   SETTLE of Windows lighting the displays for somebody's input>

    python desk_replaced.py report <helper log dir>

Counted from DEVKIT_ACCEPTANCE_SINCE, this PC's last clean install, by when somebody came back:
the standby itself is from before the install that replaced the helper. Only a standby ordered by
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
STANDBY = "monitor to standby"  # one desk monitor ahead of Windows, or every one
WOKEN = "input or media at the desk -> desk monitor back on"
WOKEN_FIRST = "sleep -> desk monitor woken first"
CLOSING = "helper closing ("  # an orderly end wakes them itself
LIT = re.compile(r"^displays lit again -> .*\(last input (\d+) s ago,")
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


def measure(lines: Iterable[str], since: datetime, now: datetime) -> dict[str, int]:
    """Both readings, by name. Pure."""
    woken = dark = 0
    remembering: set[str] = set()
    ordered_by: str | None = None  # the helper whose standby is not known to have ended
    back: datetime | None = None  # when somebody came back to a standby from another helper
    for when, pid, message in events(lines):
        if back is not None and when - back > SETTLE:
            dark += back >= since
            ordered_by = back = None
        if message.startswith(REMEMBERS):
            remembering.add(pid)
        elif message.endswith(STANDBY):
            # a later stage of a standby taken over is still the one taken over
            if ordered_by is None and pid in remembering:
                ordered_by = pid
        elif message == WOKEN:
            woken += ordered_by not in (None, pid) and when >= since
            ordered_by = back = None
        elif message == WOKEN_FIRST or message.startswith(CLOSING):
            ordered_by = back = None
        elif ordered_by not in (None, pid) and back is None:
            lit = LIT.match(message)
            if lit and int(lit.group(1)) <= SOMEBODY:
                back = when
    if back is not None and now - back > SETTLE:
        dark += back >= since
    return {"woken_after_replacement": woken, "left_dark_after_replacement": dark}


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("log_dir", type=Path)
    args = parser.parse_args(argv)
    installed = os.environ.get("DEVKIT_ACCEPTANCE_SINCE")
    since = datetime.fromisoformat(installed) if installed else datetime.min
    lines = _read(args.log_dir / "tvshell.old.log") + _read(args.log_dir / "tvshell.log")
    for name, value in measure(lines, since, datetime.now()).items():
        print(f"{name} = {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
