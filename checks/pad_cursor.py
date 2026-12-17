"""Where the controller's cursor shows while the game is played, for the `pad-cursor` check.

The pointer a controller moves in the game's menus is Windows' own cursor. The helper kept
that cursor on the desk monitors, so in the game's menus on the TV there was none: it slid
along the edge of the second Dell instead (2026-12-16).

This reads the helper's trace, where it writes what Windows says of the cursor each time
that changes while the game is played on the TV with the controller and the mouse is still,
and where the cursor was once a mouse movement had taken it back. It prints the readings
devkit's `acceptance.py` reads:

    cursor_shown_on_tv = <times the cursor came up on the TV>
    cursor_shown_off_tv = <times it came up anywhere else>
    mouse_left_on_tv = <mouse movements after which it was still on the TV>
    mouse_took_it_back = <mouse movements that brought it back to the desk>

    python pad_cursor.py report <log dir> [--since-file <installed exe>]

Only lines after the installed helper's build time count, and only the last 24 hours.
Stdlib only, as devkit runs it with the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) cursor +(.*)$")
# The trace line's opening words (Helper.KeepMouseOnDesk) -> the reading it counts for.
READINGS = {
    "shown on the TV": "cursor_shown_on_tv",
    "shown off the TV": "cursor_shown_off_tv",
    "mouse used: still on the TV": "mouse_left_on_tv",
    "mouse used: back on the desk": "mouse_took_it_back",
}
WINDOW = timedelta(hours=24)


def count(lines: Iterable[str], since: datetime) -> dict[str, int]:
    """Each reading's count among the trace lines at or after `since`. Pure."""
    found = dict.fromkeys(READINGS.values(), 0)
    for line in lines:
        match = LINE.match(line.rstrip("\n"))
        if not match or datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f") < since:
            continue
        for words, name in READINGS.items():
            if match.group(2).startswith(words):
                found[name] += 1
    return found


def since_of(since_file: Path | None, now: datetime) -> datetime:
    """The later of 24 hours ago and `since_file`'s modification time."""
    start = now - WINDOW
    if since_file is not None and since_file.exists():
        start = max(start, datetime.fromtimestamp(since_file.stat().st_mtime))
    return start


def trace_lines(log_dir: Path) -> Iterator[str]:
    """The trace's lines, oldest first, read one at a time: the two files reach 64 MB."""
    for name in ("trace.old.log", "trace.log"):
        path = log_dir / name
        if path.exists():
            with path.open(encoding="utf-8", errors="replace") as handle:
                yield from handle


def report(log_dir: Path, since_file: Path | None, now: datetime) -> int:
    for name, value in count(trace_lines(log_dir), since_of(since_file, now)).items():
        print(f"{name} = {value}")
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
