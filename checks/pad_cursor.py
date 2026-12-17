"""Where the controller's cursor shows while the game is played, for the `pad-cursor` check.

The pointer a controller moves in the game's menus is Windows' own cursor. The helper kept
that cursor on the desk monitors, so in the game's menus on the TV there was none: it slid
along the edge of the second Dell instead (2026-12-16).

This reads the helper's trace: what the controller holds (`pad`), which window a press found
focused (`press`), and what Windows says of the cursor (`cursor`). It prints the readings
devkit's `acceptance.py` reads:

    cursor_shown_on_tv = <times the stick moved a cursor shown on the TV, as in a menu>
    cursor_shown_off_tv = <times the cursor came up anywhere else>
    stick_left_without_cursor = <times the stick was used in the game, the desk keeping the cursor>
    mouse_left_on_tv = <mouse movements after which it was still on the TV>
    mouse_took_it_back = <mouse movements that brought it back to the desk>

    python pad_cursor.py report <log dir> [--since-file <installed exe>]

The first is not a count of "shown" lines: the cursor flashes for 0.1 s as the game takes
focus, with no menu open. The third does not rely on the helper's own view of when the
controller has the cursor: the helper once waited 5 s after the mouse, skipped the same 5 s
in its `cursor` lines, and the fault at 20:01:21 on 2026-12-16 went uncounted.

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

LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) (\w+) +(.*)$")
AT = re.compile(r" at (-?\d+),(-?\d+)")
# A press that found the game focused on the TV: the focused window is the game's.
GAME_FOCUSED = re.compile(r"\bgame (0x[0-9A-F]+),.* \| focus .* on tv \1\b")
# The cursor lines' opening words (Helper.KeepMouseOnDesk).
LENT = "lent to the game"
TAKEN = "taken from the game"
SHOWN = "shown on the TV"
HIDDEN = "hidden"
# ...and those that count by themselves -> the reading each counts for.
READINGS = {
    "shown off the TV": "cursor_shown_off_tv",
    "mouse used: still on the TV": "mouse_left_on_tv",
    "mouse used: back on the desk": "mouse_took_it_back",
}
IN_MENU = "cursor_shown_on_tv"
STRANDED = "stick_left_without_cursor"
WINDOW = timedelta(hours=24)

# A cursor in a menu: on screen this long, and moved this many pixels meanwhile.
MENU_SHOWN = timedelta(seconds=0.5)
MENU_MOVED = 20
# Stick use without the cursor: this long, with no rest longer than STICK_REST. The mouse has
# the cursor at once while a hand is on it, so a moment of both is no fault; on 2026-12-16 it
# was 4.8 s.
STRANDED_FOR = timedelta(seconds=2)
STICK_REST = timedelta(seconds=1)
# A helper that stopped leaves the stick held in its last line.
SILENCE = timedelta(seconds=5)


class Menu:
    """A spell of the cursor shown on the TV, and whether the stick moved it."""

    def __init__(self) -> None:
        self.start: datetime | None = None
        self.at = (0, 0)
        self.stick = False

    def cursor(self, when: datetime, said: str, held: bool) -> bool:
        """Take one `cursor` line; True when it ends a spell the stick moved the cursor in."""
        place = AT.search(said)
        shown = said.startswith(SHOWN)
        if place is None or not (shown or said.startswith(HIDDEN)):
            self.start = None  # the desk has it, or it was just lent
            return False
        at = (int(place.group(1)), int(place.group(2)))
        if self.start is None:
            if shown:
                self.start, self.at, self.stick = when, at, held
            return False
        if shown:
            return False  # the same spell, after a pause with nothing pressed
        moved = max(abs(at[0] - self.at[0]), abs(at[1] - self.at[1])) >= MENU_MOVED
        lasted = when - self.start >= MENU_SHOWN
        self.start = None
        return self.stick and moved and lasted


class Stranded:
    """Stick use in the focused game while the desk has the cursor."""

    def __init__(self) -> None:
        self.lent = False
        self.since: datetime | None = None
        self.last_use: datetime | None = None
        self.counted = False

    def stop(self) -> None:
        self.since = self.last_use = None
        self.counted = False

    def step(self, when: datetime, held_before: bool, held: bool, game_focused: bool) -> bool:
        """Take one line of any kind; True when this use has just lasted too long."""
        if self.lent:
            return False
        rested = self.last_use is None or when - self.last_use > STICK_REST
        if rested and not held_before:
            self.stop()  # whatever was used before the rest is a use of its own
        if held_before or held:
            self.last_use = when
        if self.last_use is None:
            return False
        if self.since is None:
            if game_focused:
                self.since = when
            return False
        if self.counted or when - self.since < STRANDED_FOR:
            return False
        self.counted = True
        return True


def count(lines: Iterable[str], since: datetime) -> dict[str, int]:
    """Each reading's count among the trace lines at or after `since`. Pure."""
    found = dict.fromkeys((IN_MENU, *READINGS.values(), STRANDED), 0)
    menu, stranded = Menu(), Stranded()
    held = False
    previous: datetime | None = None
    for line in lines:
        match = LINE.match(line.rstrip("\n"))
        if not match:
            continue
        when = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f")
        kind, said = match.group(2), match.group(3)
        counts = when >= since
        if previous is not None and when - previous > SILENCE:
            stranded.stop()
            held = False
        previous = when
        held_before = held
        if kind == "pad":
            held = "LS-" in said
            menu.stick = menu.stick or held
        elif kind == "focus":
            stranded.stop()  # the next press says which window has it
        focused = kind == "press" and GAME_FOCUSED.search(said) is not None
        # Before the cursor line is read: "lent" ends a use, and says how long it was.
        if stranded.step(when, held_before, held, focused) and counts:
            found[STRANDED] += 1
        if kind != "cursor":
            continue
        if menu.cursor(when, said, held) and counts:
            found[IN_MENU] += 1
        if said.startswith(LENT):
            stranded.lent = True
            stranded.stop()
        elif said.startswith((TAKEN, "mouse used")):
            stranded.lent = False
            stranded.stop()
        for words, name in READINGS.items():
            if said.startswith(words) and counts:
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
