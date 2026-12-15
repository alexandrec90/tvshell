"""What stood behind the second Dell's half-width picture, for the `dell-wake` check.

On 2026-12-14 the second Dell (DISPLAY5, the motherboard's Intel output) woke from the
night showing the left half of its 1920x1200 picture stretched across the screen; only
its power button cleared it. Windows and the monitor both reported a correct 1920x1200
signal throughout, so no software can read the fault itself: only the owner sees it.
Two things had touched that Dell while it slept, and this counts both:

    ddc_off_while_screens_off = <DDC "off" sent to a desk monitor while Windows had the
                                 screens off>  (02:38:06, 19 s after Windows' 02:37:47)

The "off" was monitor-idle-off.ps1's (host-scripts) that night; the helper's `DeskBlank` has
since taken its job over, so both its log and the helper's standby lines count.
    whole_layout_tv_fixes = <TV resolution fixes the helper made by re-applying every
                             display's path>  (the deploy's drill, 06:30)

and, unbounded, whether the window held the case at all:

    screens_off_periods = <times Windows switched the screens off>
    tv_fixes = <TV resolution fixes of either way>

and the fault itself, as only the owner can see it:

    owner_marked_wrong_wakes = <marks taken from the tray's "A desk monitor woke with a
                                wrong picture">

    python desk_wake.py report <helper log dir> <idle-off log> [--since-file <file> ...]

Only the last 24 hours count, cut at the newest `--since-file` (the installed helper, the
idle script): what older code did is not this fix's result. Stdlib only, as devkit runs it
with the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

HELPER = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) +\w+ +helper\[\d+\] (.*)$")
IDLE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) idle [\d.]+s -> off: (.*)$")
SCREENS_OFF = "Windows turned the displays off or dimmed"
SCREENS_ON = "Windows turned the displays on"
HELPER_STANDBY = "monitor to standby"  # DeskBlank's "-> desk monitor" / "second desk monitor"
TV_FIX = re.compile(r"^the TV is at \d+x\d+, at -?\d+,-?\d+(?: \((.*)\))?$")
WHOLE_LAYOUT = "SetDisplayConfig, the whole layout"
# The ERROR the tray's "A desk monitor woke with a wrong picture" logs: the owner saw it on the
# glass. Must match `Mark.DeskWokeWrong` and the mark's ERROR in helper/TvShell.cs.
WOKE_WRONG = "problem marked on the TV (the tray menu: a desk monitor woke with a wrong picture)"
WINDOW = timedelta(hours=24)


def helper_events(lines: Iterable[str], since: datetime) -> list[tuple[datetime, str]]:
    """`(time, message)` of each tray-helper line at or after `since`, by time. Pure."""
    found = []
    for line in lines:
        match = HELPER.match(line.rstrip("\n"))
        if not match:
            continue
        when = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f")
        if when >= since:
            found.append((when, match.group(2)))
    found.sort(key=lambda e: e[0])
    return found


def ddc_offs(lines: Iterable[str], since: datetime) -> list[datetime]:
    """Times monitor-idle-off.ps1 switched at least one monitor off, at or after `since`. Pure."""
    found = []
    for line in lines:
        match = IDLE.match(line.rstrip("\n"))
        if match and match.group(2).strip():
            when = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
            if when >= since:
                found.append(when)
    return found


def screens_off(
    events: list[tuple[datetime, str]], now: datetime
) -> list[tuple[datetime, datetime]]:
    """`(off, on)` periods Windows had the screens off; one still open ends at `now`. Pure."""
    periods = []
    start = None
    for when, message in events:
        if message == SCREENS_OFF and start is None:
            start = when
        elif message == SCREENS_ON and start is not None:
            periods.append((start, when))
            start = None
    if start is not None:
        periods.append((start, now))
    return periods


def measure(
    helper_lines: Iterable[str], idle_lines: Iterable[str], since: datetime, now: datetime
) -> dict[str, int]:
    """The five readings, by name. Pure."""
    events = helper_events(helper_lines, since)
    periods = screens_off(events, now)
    offs = ddc_offs(idle_lines, since) + [t for t, m in events if m.endswith(HELPER_STANDBY)]
    fixes = [found for _, m in events if (found := TV_FIX.match(m))]
    return {
        "ddc_off_while_screens_off": sum(any(a <= t <= b for a, b in periods) for t in offs),
        "whole_layout_tv_fixes": sum(f.group(1) == WHOLE_LAYOUT for f in fixes),
        "screens_off_periods": len(periods),
        "tv_fixes": len(fixes),
        "owner_marked_wrong_wakes": sum(m.startswith(WOKE_WRONG) for _, m in events),
    }


def since_of(since_files: list[Path], now: datetime) -> datetime:
    """The latest of 24 hours ago and each existing `since_files` modification time."""
    start = now - WINDOW
    for path in since_files:
        if path.exists():
            start = max(start, datetime.fromtimestamp(path.stat().st_mtime))
    return start


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []


def report(log_dir: Path, idle_log: Path, since_files: list[Path], now: datetime) -> int:
    helper_lines = _read(log_dir / "tvshell.old.log") + _read(log_dir / "tvshell.log")
    readings = measure(helper_lines, _read(idle_log), since_of(since_files, now), now)
    for name, value in readings.items():
        print(f"{name} = {value}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("log_dir", type=Path)
    rep.add_argument("idle_log", type=Path)
    rep.add_argument("--since-file", type=Path, action="append", default=[])
    args = parser.parse_args(argv)
    return report(args.log_dir, args.idle_log, args.since_file, datetime.now())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
