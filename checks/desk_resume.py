"""Whether the desk monitors are left on when the PC wakes, for the `desk-resume` check.

The helper (`DeskBlank`) sends the desk monitors to standby once nobody has touched anything for
the power plan's monitor timeout. Windows' idle clock runs on through a sleep, so until
2026-12-25 the helper took a PC just woken for one left alone for hours. From its log:

    wakes_after_long_idle = <times Windows lit the displays with the last input longer ago than
                             the timeout, by the line that also says how long ago>
    standbys_on_waking = <standbys of a desk monitor ordered within SOON of Windows lighting the
                          displays, whatever the helper said of the idle time>

    python desk_resume.py report <helper log dir>

Counted from DEVKIT_ACCEPTANCE_SINCE, this PC's last clean install. Without it, from the first
line only the fixed helper writes, so no older helper's fault counts. Stdlib only, as devkit
runs it with the machine's Python.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

HELPER = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) +\w+ +helper\[\d+\] (.*)$")
# The messages below must match helper/TvShell.cs (tests/test_desk_resume_check.py reads it).
SCREENS_ON = "Windows turned the displays on"
LIT = re.compile(
    r"^displays lit again -> the desk's idle time starts now"
    r" \(last input (\d+) s ago, monitor timeout (\d+) s\)$"
)
STANDBY = "monitor to standby"  # one desk monitor ahead of Windows, or every one
# The timeout is ten minutes and the first standby goes 30 s before it: none is due this soon.
SOON = timedelta(seconds=500)
GRACE = 30  # seconds past the timeout at which the old helper sent every monitor off


def events(lines: Iterable[str]) -> list[tuple[datetime, str]]:
    """`(time, message)` of each tray-helper line, in the log's order. Pure."""
    found = []
    for line in lines:
        match = HELPER.match(line.rstrip("\n"))
        if match:
            when = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f")
            found.append((when, match.group(2)))
    return found


def measure(lines: Iterable[str], since: datetime | None) -> dict[str, int]:
    """Both readings, by name; `since` None counts from the fixed helper's first line. Pure."""
    seen = events(lines)
    if since is None:
        since = next((when for when, message in seen if LIT.match(message)), datetime.max)
    wakes = standbys = 0
    lit: datetime | None = None
    for when, message in seen:
        if message == SCREENS_ON:
            lit = when  # kept from before `since`: the first line of a wake may be just before it
        if when < since:
            continue
        said = LIT.match(message)
        if said:
            wakes += int(said.group(1)) >= int(said.group(2)) + GRACE > GRACE
        elif message.endswith(STANDBY):
            standbys += lit is not None and when - lit < SOON
    return {"wakes_after_long_idle": wakes, "standbys_on_waking": standbys}


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("log_dir", type=Path)
    args = parser.parse_args(argv)
    installed = os.environ.get("DEVKIT_ACCEPTANCE_SINCE")
    since = datetime.fromisoformat(installed) if installed else None
    lines = _read(args.log_dir / "tvshell.old.log") + _read(args.log_dir / "tvshell.log")
    for name, value in measure(lines, since).items():
        print(f"{name} = {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
