"""Big Picture restarted twice on one quit of the game, for the `big-picture-restart` check.

When the game exits, the helper closes Big Picture 3 s on and opens it 4 s after that. If
the game was started again inside those 7 s, the open was still pending, and fired the
moment the game next exited, followed by that exit's own close and open: Big Picture
opened, closed and opened again on the TV (2026-12-12, 20:21 and 20:27).

This reads the helper's own log, the record of what it sent Steam, in the owner's terms:
a quit of the game after which the helper opens Big Picture at once, before its close,
is a double restart. It prints the two readings devkit's `acceptance.py` reads:

    double_restarts = <quits of the game answered by an open before the close>
    quick_relaunches = <quits followed by a new game session within 10 s>

The second says whether the window held the case at all: zero double restarts out of
zero quick relaunches proves nothing yet.

    python bp_restarts.py report <log dir> [--since-file <installed exe>]

Only lines after the installed helper's build time count, and only the last 24 hours:
what an older helper did is not this fix's result. Stdlib only, as devkit runs it with
the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) +\w+ +helper\[(\d+)\] (.*)$")
GAME_CLOSED = "game closed -> restarting Big Picture"
OPEN = "steam://open/bigpicture"
NEW_SESSION = "(a new game session)"
# An open this soon after the quit cannot be that quit's own: its own comes 7 s on.
STALE_OPEN_SECONDS = 2.0
QUICK_RELAUNCH_SECONDS = 10.0
WINDOW = timedelta(hours=24)


def events(lines: Iterable[str], since: datetime) -> list[tuple[datetime, int, str]]:
    """`(time, helper pid, message)` of each tray-helper line at or after `since`. Pure."""
    found = []
    for line in lines:
        match = LINE.match(line.rstrip("\n"))
        if not match:
            continue
        when = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f")
        if when >= since:
            found.append((when, int(match.group(2)), match.group(3)))
    found.sort(key=lambda e: e[0])
    return found


def count(found: list[tuple[datetime, int, str]]) -> tuple[int, int]:
    """`(double restarts, quick relaunches)` among `found`, sorted by time. Pure."""
    double = quick = 0
    for i, (when, pid, message) in enumerate(found):
        if message != GAME_CLOSED:
            continue
        later = [(w, m) for w, p, m in found[i + 1 :] if p == pid]
        if any(m == OPEN and (w - when).total_seconds() <= STALE_OPEN_SECONDS for w, m in later):
            double += 1
        if any(
            NEW_SESSION in m and (w - when).total_seconds() <= QUICK_RELAUNCH_SECONDS
            for w, m in later
        ):
            quick += 1
    return double, quick


def since_of(since_file: Path | None, now: datetime) -> datetime:
    """The later of 24 hours ago and `since_file`'s modification time."""
    start = now - WINDOW
    if since_file is not None and since_file.exists():
        start = max(start, datetime.fromtimestamp(since_file.stat().st_mtime))
    return start


def report(log_dir: Path, since_file: Path | None, now: datetime) -> int:
    lines: list[str] = []
    for name in ("tvshell.old.log", "tvshell.log"):
        path = log_dir / name
        if path.exists():
            lines += path.read_text(encoding="utf-8", errors="replace").splitlines()
    double, quick = count(events(lines, since_of(since_file, now)))
    print(f"double_restarts = {double}")
    print(f"quick_relaunches = {quick}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("log_dir", type=Path)
    rep.add_argument("--since-file", type=Path)
    args = parser.parse_args(argv)
    return report(args.log_dir, args.since_file, datetime.now())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
