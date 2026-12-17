"""Whether the desk monitors sleep while only the TV plays, for the `desk-tv-only` check.

A playing TV app holds every display on, so Windows' own timeout never darkens the desk. The
helper (`DeskBlank`) does it instead: 30 s past the timeout with the displays still on and no
media or game at the desk, every desk monitor goes to standby, and back on at the next input.

From the helper's log, since the first helper that also keeps the desk on for media:

    tv_only_standbys = <times every desk monitor went to standby that way and came back on>
    desk_standby_refused = <times the monitors would not go>

and from the desk as it is now, by `TvShell.exe desk-blank read` (read-only):

    desk_lit_under_tv_only = 1 when the desk is lit long after it should have gone dark
    desk_dark_with_someone_back = 1 when it is still dark though somebody is back at it

    python desk_tv_only.py report <TvShell.exe> <helper log dir> [--since <ISO time>]

Stdlib only, as devkit runs it with the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

HELPER = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) +\w+ +helper\[\d+\] (.*)$")
READ = re.compile(r"power=(-?\d+) timeout=(\d+) idle=(\d+) media=(\S+)")
FOCUS = re.compile(r"^focus -> (.+?)\[\d+\].* on (desk|tv|off-screen)$")
STARTED = "helper started"
# The messages below must match helper/TvShell.cs (tests/test_desk_tv_only_check.py reads it).
ALL_STANDBY = "desk idle and the displays held on -> desk monitor to standby"
REFUSED = "desk monitor refused DDC/CI standby: it stays on while the TV plays"
BACK_ON = "desk monitor back on"
SCREENS_OFF = "Windows turned the displays off or dimmed"
SCREENS_ON = "Windows turned the displays on"
HOLDING = "media is playing on the desk -> holding the displays on"
RELEASED = "no media on the idle desk any more -> the displays may switch off"
GAME = "game.cfg: game process "

ON = 1  # VCP 0xD6; -1 is no answer, anything else some kind of off
# Seconds past the timeout before a lit desk is a fault. The helper acts at 30, but media keeps
# the desk on for 180 after it was last seen, and 30 more once the displays are let go.
LATE = 300
# Somebody is back when the last input is this recent (the helper wakes the desk below the timeout
# less 30), and has been for long enough for a refused wake to have been sent again.
BACK_BEFORE, BACK_FOR = 60, 20


class State(NamedTuple):
    """What the helper's log says holds now."""

    standbys: int = 0  # of every desk monitor, each followed by the wake
    refused: int = 0
    screens_on: bool = True
    holding: bool = False  # the helper holds the displays on for media at the desk
    game_at_desk: bool = False


def events(lines: Iterable[str], since: datetime) -> list[str]:
    """Each tray-helper message at or after `since`, in the log's order. Pure."""
    found = []
    for line in lines:
        match = HELPER.match(line.rstrip("\n"))
        if match and datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f") >= since:
            found.append(match.group(2))
    return found


def replay(messages: Iterable[str]) -> State:
    """The helper's log, read through. Pure. A standby the helper ended by closing has no wake
    line, and is not counted either way."""
    standbys = refused = 0
    asleep, screens_on, holding, game, at_desk = False, True, False, "", ""
    for message in messages:
        focus = FOCUS.match(message)
        if message.startswith(STARTED):
            asleep, screens_on, holding, at_desk = False, True, False, ""
        elif message.startswith(GAME):
            game = message.removeprefix(GAME).strip().lower()
        elif message == ALL_STANDBY:
            asleep = True
        elif message.endswith(BACK_ON):
            standbys += asleep
            asleep = False
        elif message == REFUSED:
            refused += 1
        elif message in (SCREENS_ON, SCREENS_OFF):
            screens_on = message == SCREENS_ON
        elif message in (HOLDING, RELEASED):
            holding = message == HOLDING
        elif focus:
            at_desk = focus.group(1).lower() if focus.group(2) == "desk" else ""
    return State(standbys, refused, screens_on, holding, bool(game) and at_desk == game)


def measure(read: str, lines: Iterable[str], since: datetime) -> dict[str, int]:
    """The readings, by name, from `desk-blank read` and the helper's log. Pure; raises
    ValueError when the helper printed something else, which is never a pass."""
    live = READ.search(read)
    if not live:
        raise ValueError(f"not a desk-blank read line: {read!r}")
    power, timeout, idle = (int(live.group(i)) for i in (1, 2, 3))
    state = replay(events(lines, since))
    at_desk = live.group(4) != "-" or state.holding or state.game_at_desk
    held_on = timeout > 0 and state.screens_on
    return {
        "tv_only_standbys": state.standbys,
        "desk_standby_refused": state.refused,
        "desk_lit_under_tv_only": int(
            held_on and not at_desk and power == ON and idle >= timeout + LATE
        ),
        "desk_dark_with_someone_back": int(
            held_on and power not in (ON, -1) and BACK_FOR <= idle <= timeout - BACK_BEFORE
        ),
    }


def ask(exe: Path) -> str:
    """The live desk, from a read-only mode of the installed helper."""
    done = subprocess.run(  # noqa: S603 - the installed helper, fixed arguments
        [str(exe), "desk-blank", "read"], capture_output=True, text=True, check=False, timeout=60
    )
    return done.stdout.strip()


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []


def report(exe: Path, log_dir: Path, since: datetime) -> int:
    read = ask(exe)
    lines = _read(log_dir / "tvshell.old.log") + _read(log_dir / "tvshell.log")
    for name, value in measure(read, lines, since).items():
        print(f"{name} = {value}")
    print(f"# now: {read}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("exe", type=Path)
    rep.add_argument("log_dir", type=Path)
    rep.add_argument("--since", type=datetime.fromisoformat, default=datetime.min)
    args = parser.parse_args(argv)
    return report(args.exe, args.log_dir, args.since)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
