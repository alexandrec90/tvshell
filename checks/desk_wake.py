"""What stood behind the second Dell's half-width picture, for the `dell-wake` check.

On 2026-12-14 the second Dell (DISPLAY5, the motherboard's Intel output) woke from the
night showing the left half of its 1920x1200 picture stretched across the screen; only
its power button cleared it. Windows and the monitor both reported a correct 1920x1200
signal throughout, so no software can read the fault itself: only the owner sees it, and
marks it from the tray's "A desk monitor woke with a wrong picture":

    owner_marked_wrong_wakes = <those marks>
    nights_woken_whole = <nights the screens were off, after which the owner used the desk
                          and marked nothing>

A mark that is missing proves something only where the owner would have seen the fault. So a
night is Windows holding the screens off for NIGHT or longer with the PC awake, as it was that
night, and it lasts until somebody uses the desk: at 06:11 and 11:04 on 2026-12-19 one input lit
the screens and nobody stayed. Used is the screens lit for USED or longer, past Windows' own
timeout so that input went on, with a window on the desk focused by hand and the second Dell
answering its wake.

Two things had touched that Dell while it slept, and this counts both:

    ddc_off_while_screens_off = <DDC "off" sent to a desk monitor while Windows had the
                                 screens off>  (02:38:06, 19 s after Windows' 02:37:47)

The "off" was monitor-idle-off.ps1's (host-scripts) that night; the helper's `DeskBlank` has
since taken its job over, so both its log and the helper's standby lines count.
    whole_layout_tv_fixes = <TV resolution fixes the helper made by re-applying every
                             display's path>  (the deploy's drill, 06:30)

and, unbounded:

    screens_off_periods = <times Windows switched the screens off>
    tv_fixes = <TV resolution fixes of either way>

    python desk_wake.py report <helper log dir> <idle-off log> [--since-file <file> ...]
                               [--nights-since <ISO time>]

Everything but the nights counts from the newest `--since-file` (the installed helper, the idle
script), or for the last 24 hours when there is none: what older code did is not this fix's
result. The nights count from `--nights-since`, since they are too rare to begin again at every
install. Stdlib only, as devkit runs it with the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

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
WOKEN = "input or media at the desk -> desk monitor back on"
STARTED = "helper started: "
SUSPEND = "power: Suspend"
ENDS = (STARTED, "helper closing (", SUSPEND)  # what the helper saw of the desk ends here
FOCUS = re.compile(r"^focus -> (.+?)\[\d+\].* on desk$")
NOT_BY_HAND = frozenset({"pythonw", "python", "LockApp"})  # scheduled jobs, and the lock screen
WINDOW = timedelta(hours=24)
NIGHT = timedelta(hours=4)
USED = timedelta(minutes=12)  # Windows' monitor timeout is 10
TOLD_AT_ONCE = timedelta(seconds=5)  # Windows tells a new helper the screens are off as it starts

Event = tuple[datetime, str]


class Off(NamedTuple):
    """A time Windows had the screens off."""

    start: datetime
    end: datetime
    lit: bool  # the helper saw them come on again
    awake: bool  # the PC did not sleep meanwhile


def helper_events(lines: Iterable[str]) -> list[Event]:
    """`(time, message)` of each tray-helper line, by time. Pure."""
    found = []
    for line in lines:
        match = HELPER.match(line.rstrip("\n"))
        if match:
            when = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f")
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


def screens_off(events: list[Event], now: datetime) -> list[Off]:
    """The periods Windows had the screens off; one still open ends at `now`. Pure.

    One a new helper takes over goes on when Windows tells it at once that they are off;
    otherwise it ended unseen, by that helper's start at the latest."""
    periods = []
    start = started = None
    awake = True
    for when, message in events:
        if start is None:
            if message == SCREENS_OFF:
                start, started, awake = when, None, True
            continue
        if started is not None and (when - started > TOLD_AT_ONCE or message == SCREENS_ON):
            periods.append(Off(start, started, False, awake))
            start = when if message == SCREENS_OFF else None
            started, awake = None, True
        elif message == SCREENS_OFF:
            started = None
        elif message == SCREENS_ON:
            periods.append(Off(start, when, True, awake))
            start = None
        elif message.startswith(STARTED):
            started = when
        elif message == SUSPEND:
            awake = False
    if start is not None:
        periods.append(Off(start, started or now, False, awake))
    return periods


def desk_used(events: list[Event], lit: datetime, until: datetime) -> bool:
    """Whether somebody used the desk from `lit`, when the screens came on, to `until`. Pure."""
    after = [(when, message) for when, message in events if lit < when <= until]
    until = min([until, *(when for when, message in after if message.startswith(ENDS))])
    seen = [message for when, message in after if when <= until]
    by_hand = any((m := FOCUS.match(s)) and m.group(1) not in NOT_BY_HAND for s in seen)
    return until - lit >= USED and WOKEN in seen and by_hand


def nights_woken_whole(events: list[Event], now: datetime) -> int:
    """The nights after which somebody used the desk and marked no wrong picture. Pure."""
    nights = 0
    began: datetime | None = None  # the night nobody has used the desk since
    periods = screens_off(events, now)
    for n, period in enumerate(periods, 1):
        until = periods[n].start if n < len(periods) else now
        if not (period.lit and period.awake):
            began = None
            continue
        if began is None and period.end - period.start >= NIGHT:
            began = period.start
        if began is not None and desk_used(events, period.end, until):
            marked = any(m.startswith(WOKE_WRONG) for t, m in events if began <= t <= until)
            nights += not marked
            began = None
    return nights


def measure(
    helper_lines: Iterable[str],
    idle_lines: Iterable[str],
    since: datetime,
    now: datetime,
    nights_since: datetime,
) -> dict[str, int]:
    """The readings, by name. Pure."""
    logged = helper_events(helper_lines)
    events = [event for event in logged if event[0] >= since]
    # of the whole log: a helper installed in the night did not see the screens go off
    periods = [period for period in screens_off(logged, now) if period.end >= since]
    offs = ddc_offs(idle_lines, since) + [t for t, m in events if m.endswith(HELPER_STANDBY)]
    fixes = [found for _, m in events if (found := TV_FIX.match(m))]
    return {
        "owner_marked_wrong_wakes": sum(m.startswith(WOKE_WRONG) for _, m in events),
        "nights_woken_whole": nights_woken_whole([e for e in logged if e[0] >= nights_since], now),
        "ddc_off_while_screens_off": sum(any(p.start <= t <= p.end for p in periods) for t in offs),
        "whole_layout_tv_fixes": sum(f.group(1) == WHOLE_LAYOUT for f in fixes),
        "screens_off_periods": len(periods),
        "tv_fixes": len(fixes),
    }


def since_of(since_files: list[Path], now: datetime) -> datetime:
    """The newest modification time of the `since_files` there are, else 24 hours ago."""
    times = [datetime.fromtimestamp(p.stat().st_mtime) for p in since_files if p.exists()]
    return max(times, default=now - WINDOW)


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []


def report(
    log_dir: Path,
    idle_log: Path,
    since_files: list[Path],
    now: datetime,
    nights_since: datetime = datetime.min,
) -> int:
    helper_lines = _read(log_dir / "tvshell.old.log") + _read(log_dir / "tvshell.log")
    since = since_of(since_files, now)
    readings = measure(helper_lines, _read(idle_log), since, now, nights_since)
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
    rep.add_argument("--nights-since", type=datetime.fromisoformat, default=datetime.min)
    args = parser.parse_args(argv)
    return report(args.log_dir, args.idle_log, args.since_file, datetime.now(), args.nights_since)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
