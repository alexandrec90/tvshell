"""Whether the desk monitors sleep while only the TV plays, for the `desk-tv-only` check.

A playing TV app holds every display on, so Windows' own timeout never darkens the desk. The
helper (`DeskBlank`) does it instead: 30 s past the timeout with the displays still on and no
media or game at the desk, every desk monitor goes to standby, and back on at the next input.

The helper's own "to standby" line says only that one monitor took the command, and its "back
on" that those which answered read on. So what counts is the line after each, with the power
state every desk monitor reported for itself (`DeskBlank.After`):

    desk monitors after the standby: DISPLAY1=4,DISPLAY5=4

From the helper's log, since the first helper that also keeps the desk on for media:

    tv_only_standbys = <times every desk monitor, two at least, read as in standby that way
                        while a title played on the TV, and every one read as on after the wake>
    desk_standby_refused = <times the monitors would not go>
    desk_left_lit_by_standby = <standbys after which a desk monitor still read as on>
    desk_left_dark_by_wake = <wakes after which a desk monitor did not read as on, or was silent>

and from the desk as it is now, by `TvShell.exe desk-blank read` (read-only):

    desk_lit_under_tv_only = 1 when any desk monitor is lit long after it should have gone dark
    desk_dark_with_someone_back = 1 when any does not read as on though somebody is back at it

That something played is read from `tv-watch.log`, which the helper (`TvWatch`) writes once a
minute while a title is open on Tubi or Prime Video: the line before the standby and the one after
it, each within SAMPLED, both have to say it was playing. The displays being held on is no proof:
on 2026-12-25 at 16:06:47 the TV showed only Steam, with a game being launched (the checker,
2026-12-27). Live TV and YouTube write no such line, so a standby under them is not counted.

Unbounded: desk_standbys_nothing_seen_playing, the standbys whole but for that; and
desk_standby_unread, the standbys after which a monitor did not answer. Such a one proves nothing,
so it is not counted as a standby.

    python desk_tv_only.py report <TvShell.exe> <helper log dir> [--since <ISO time>]

Stdlib only, as devkit runs it with the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

HELPER = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) +\w+ +helper\[\d+\] (.*)$")
READ = re.compile(r"power=-?\d+ timeout=(\d+) idle=(\d+) media=(\S+) .*\beach=(\S+)")
EACH = re.compile(r"\w+=(-?\d+)(?:,|$)")
FOCUS = re.compile(r"^focus -> (.+?)\[\d+\].* on (desk|tv|off-screen)$")
WATCH = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) service=\w+ playing=([01]) ")
STARTED = "helper started"
# The messages below must match helper/TvShell.cs (tests/test_desk_tv_only_check.py reads it).
ALL_STANDBY = "desk idle and the displays held on -> desk monitor to standby"
REFUSED = "desk monitor refused DDC/CI standby: it stays on while the TV plays"
AFTER_STANDBY = "desk monitors after the standby: "
AFTER_WAKE = "desk monitors after the wake: "
SCREENS_OFF = "Windows turned the displays off or dimmed"
SCREENS_ON = "Windows turned the displays on"
HOLDING = "media is playing on the desk -> holding the displays on"
RELEASED = "no media on the idle desk any more -> the displays may switch off"
GAME = "game.cfg: game process "

ON = 1  # VCP 0xD6; -1 is no answer, anything else some kind of off
MONITORS = 2  # the owner's desk: a standby that read fewer says nothing of the other Dell
# Seconds past the timeout before a lit desk is a fault. The helper acts at 30, but media keeps
# the desk on for 180 after it was last seen, and 30 more once the displays are let go.
LATE = 300
# Somebody is back when the last input is this recent (the helper wakes the desk below the timeout
# less 30), and has been for long enough for a refused wake to have been sent again.
BACK_BEFORE, BACK_FOR = 60, 20
# A monitor can miss one question, so a silent one is asked again before it counts as dark.
ASKS, ASK_AGAIN = 3, 5.0
SAMPLED = timedelta(seconds=90)  # tv-watch.log has a line a minute while a title is open

Event = tuple[datetime, str]


class State(NamedTuple):
    """What the helper's log says happened, and what holds now."""

    standbys: int = 0  # of every desk monitor under a playing TV, then the wake of every one
    nothing_playing: int = 0  # the same, with nothing seen playing on the TV
    refused: int = 0
    left_lit: int = 0
    left_dark: int = 0
    unread: int = 0
    screens_on: bool = True
    holding: bool = False  # the helper holds the displays on for media at the desk
    game_at_desk: bool = False


def events(lines: Iterable[str], since: datetime) -> list[Event]:
    """`(time, message)` of each tray-helper line at or after `since`, in the log's order. Pure."""
    found = []
    for line in lines:
        match = HELPER.match(line.rstrip("\n"))
        if not match:
            continue
        when = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f")
        if when >= since:
            found.append((when, match.group(2)))
    return found


def samples(watch: Iterable[str]) -> list[tuple[datetime, bool]]:
    """`(time, a title was playing)` of each line of tv-watch.log. Pure."""
    found = map(WATCH.match, watch)
    return [
        (datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"), m.group(2) == "1") for m in found if m
    ]


def was_playing(seen: list[tuple[datetime, bool]], at: datetime) -> bool:
    """Whether a title played on the TV at `at`: by the last look before and the first after. Pure."""
    before = [look for look in seen if at - SAMPLED <= look[0] <= at]
    after = [look for look in seen if at < look[0] <= at + SAMPLED]
    return bool(before and after) and max(before)[1] and min(after)[1]


def powers(each: str) -> list[int]:
    """Every desk monitor's power state from `DISPLAY1=4,DISPLAY5=-1`; none for `-`. Pure."""
    return [int(value) for value in EACH.findall(each)]


def switches(found: Iterable[Event], seen: list[tuple[datetime, bool]]) -> State:
    """The standbys and wakes in the helper's log, by what each monitor read, and by what `seen`
    says played on the TV. Pure. A standby the helper ended by closing has no wake line, and is not
    counted as whole."""
    standbys = nothing_playing = refused = left_lit = left_dark = unread = 0
    asleep = 0  # how many monitors all read as in standby; 0 when not every one did
    playing = False  # on the TV, as the last standby was ordered
    for when, message in found:
        if message.startswith(STARTED) or message == ALL_STANDBY:
            asleep = 0
            playing = was_playing(seen, when)
        elif message == REFUSED:
            refused += 1
        elif message.startswith(AFTER_STANDBY):
            each = powers(message.removeprefix(AFTER_STANDBY))
            left_lit += ON in each
            unread += not each or -1 in each
            asleep = len(each) if len(each) >= MONITORS and min(each) > ON else 0
        elif message.startswith(AFTER_WAKE):
            each = powers(message.removeprefix(AFTER_WAKE))
            woken = all(power == ON for power in each)
            left_dark += not woken
            whole = woken and 0 < asleep <= len(each)
            standbys += whole and playing
            nothing_playing += whole and not playing
            asleep = 0
    return State(standbys, nothing_playing, refused, left_lit, left_dark, unread)


def replay(found: list[Event], seen: list[tuple[datetime, bool]]) -> State:
    """The helper's log, read through: `switches`, and what holds at its end. Pure."""
    screens_on, holding, game, at_desk = True, False, "", ""
    for _, message in found:
        focus = FOCUS.match(message)
        if message.startswith(STARTED):
            screens_on, holding, at_desk = True, False, ""
        elif message.startswith(GAME):
            game = message.removeprefix(GAME).strip().lower()
        elif message in (SCREENS_ON, SCREENS_OFF):
            screens_on = message == SCREENS_ON
        elif message in (HOLDING, RELEASED):
            holding = message == HOLDING
        elif focus:
            at_desk = focus.group(1).lower() if focus.group(2) == "desk" else ""
    return switches(found, seen)._replace(
        screens_on=screens_on, holding=holding, game_at_desk=bool(game) and at_desk == game
    )


def seconds_lit(lines: Iterable[str], now: datetime) -> float:
    """Seconds since Windows last lit the displays, infinite when the log has no such line. Pure.
    The helper counts no idle time from before it (`DeskBlank.LitAt`)."""
    for line in reversed(list(lines)):
        match = HELPER.match(line.rstrip("\n"))
        if match and match.group(2) == SCREENS_ON:
            lit = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f")
            return (now - lit).total_seconds()
    return float("inf")


def measure(
    read: str, lines: list[str], since: datetime, now: datetime, watch: Iterable[str]
) -> dict[str, int]:
    """The readings, by name, from `desk-blank read`, the helper's log and tv-watch.log. Pure;
    raises ValueError when the helper printed something else, which is never a pass."""
    live = READ.search(read)
    if not live:
        raise ValueError(f"not a desk-blank read line: {read!r}")
    timeout, idle, each = int(live.group(1)), int(live.group(2)), powers(live.group(4))
    state = replay(events(lines, since), samples(watch))
    at_desk = live.group(3) != "-" or state.holding or state.game_at_desk
    held_on = timeout > 0 and state.screens_on
    return {
        "tv_only_standbys": state.standbys,
        "desk_standby_refused": state.refused,
        "desk_left_lit_by_standby": state.left_lit,
        "desk_left_dark_by_wake": state.left_dark,
        "desk_lit_under_tv_only": int(
            held_on
            and not at_desk
            and ON in each
            and min(idle, seconds_lit(lines, now)) >= timeout + LATE
        ),
        "desk_dark_with_someone_back": int(
            held_on
            and any(power != ON for power in each)
            and BACK_FOR <= idle <= timeout - BACK_BEFORE
        ),
        "desk_standby_unread": state.unread,
        "desk_standbys_nothing_seen_playing": state.nothing_playing,
    }


def ask(exe: Path) -> str:
    """The live desk, from a read-only mode of the installed helper."""
    done = subprocess.run(
        [str(exe), "desk-blank", "read"], capture_output=True, text=True, check=False, timeout=60
    )
    return done.stdout.strip()


def ask_until_answered(exe: Path) -> str:
    """`ask`, again while a monitor is silent, ASKS times at most."""
    read = ask(exe)
    for _ in range(ASKS - 1):
        live = READ.search(read)
        if not live or -1 not in powers(live.group(4)):
            break
        time.sleep(ASK_AGAIN)
        read = ask(exe)
    return read


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []


def report(exe: Path, log_dir: Path, since: datetime) -> int:
    read = ask_until_answered(exe)
    lines = _read(log_dir / "tvshell.old.log") + _read(log_dir / "tvshell.log")
    watch = _read(log_dir / "tv-watch.log")
    for name, value in measure(read, lines, since, datetime.now(), watch).items():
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
