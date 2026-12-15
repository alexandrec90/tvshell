"""Whether a desk monitor goes dark while media plays on it, for the `desk-media` check.

The owner asked (2026-12-14) that the monitors never go off while media plays on them, a
YouTube video say. The fault needs nobody at the desk for longer than the monitor timeout,
which no half-hourly run can arrange, so the installed helper writes the case down each time
the owner really leaves something playing: once a minute, in `desk-video.log`, from 30 s past
the timeout on,

    <time> power=1 display=on idle=700 timeout=600 app=chrome video=1 sound=0 game=0

`power` is what the desk monitors answer over DDC/CI (VCP 0xD6: 1 on, 4 standby), `display`
whether Windows has the displays on, `video` that the picture of `app` on a desk monitor was
moving (read off the screen, so a muted video counts), `sound` that an app there was playing
sound. Minutes just after the desk went dark are written too, as long as the video moves.

    standby_while_desk_media = <minutes a desk monitor was dark under media, in the last 24 h
                                and since the installed helper was built, and now>
    idle_desk_video_minutes = <minutes a video played on a desk idle past the timeout, with
                               nothing but a browser or a player counting as one>

and, unbounded, how many of those minutes the installed helper itself was running, and the
moment of the run:

    idle_desk_video_minutes_this_helper, desk_media_playing, desk_standby, idle_past_timeout

    python desk_media.py report <installed TvShell.exe> <desk-video.log>

Stdlib only, as devkit runs it with the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

READ = re.compile(r"power=(-?\d+) timeout=(\d+) idle=(\d+) media=(\S+)")
LOOK = re.compile(r"app=(\S+) cells=(\d+) game=([01])")
LINE = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) power=(-?\d+) display=(on|off) idle=(\d+) "
    r"timeout=(\d+) app=(\S+) video=([01]) sound=([01]) game=([01])$"
)
LIT = (1, -1)  # VCP 0xD6: 1 on, anything else answered is some kind of off; -1 is no answer
GRACE = 30  # seconds past the timeout before the helper reads a still-lit desk as held on
WINDOW = timedelta(hours=24)
# Programs whose moving picture is a video. A game or a busy terminal moves too, and says
# nothing about the owner's request.
PLAYERS = frozenset(
    "chrome msedge firefox brave opera vivaldi vlc mpv mpc-hc64 kodi wmplayer "
    "microsoft.media.player applicationframehost".split()
)


class Minute(NamedTuple):
    """One line of desk-video.log."""

    when: datetime
    power: int
    lit: bool  # Windows has the displays on
    idle: int
    timeout: int
    app: str
    video: bool
    sound: bool
    game: bool

    @property
    def dark(self) -> bool:
        return not self.lit or self.power not in LIT

    @property
    def is_case(self) -> bool:
        """A real video on a desk idle past the timeout."""
        past = self.timeout > 0 and self.idle >= self.timeout + GRACE
        return past and self.video and not self.game and self.app.lower() in PLAYERS


def minutes(lines: Iterable[str]) -> list[Minute]:
    """Every well-formed line of desk-video.log. Pure."""
    found = []
    for line in lines:
        match = LINE.match(line.strip())
        if match:
            when, power, display, idle, timeout, app, video, sound, game = match.groups()
            found.append(
                Minute(
                    datetime.strptime(when, "%Y-%m-%d %H:%M:%S"),
                    int(power),
                    display == "on",
                    int(idle),
                    int(timeout),
                    app,
                    video == "1",
                    sound == "1",
                    game == "1",
                )
            )
    return found


def measure(
    read: str, look: str, log: Iterable[str], built: datetime, now: datetime
) -> dict[str, int]:
    """The readings, by name, from `desk-blank read`, `desk-video look` and the log. Pure;
    raises ValueError when the helper printed something else, which is never a pass."""
    live, seen = READ.search(read), LOOK.search(look)
    if not live:
        raise ValueError(f"not a desk-blank read line: {read!r}")
    if not seen:
        raise ValueError(f"not a desk-video look line: {look!r}")
    power, timeout, idle = (int(live.group(i)) for i in (1, 2, 3))
    playing = live.group(4) != "-" or (seen.group(1) != "-" and seen.group(3) == "0")
    standby = power not in LIT
    recorded = minutes(log)
    since = max(built, now - WINDOW)
    return {
        "standby_while_desk_media": int(standby and playing)
        + sum(m.dark and not m.game for m in recorded if m.when >= since),
        "idle_desk_video_minutes": sum(m.is_case for m in recorded),
        "idle_desk_video_minutes_this_helper": sum(m.is_case for m in recorded if m.when >= built),
        "desk_media_playing": int(playing),
        "desk_standby": int(standby),
        "idle_past_timeout": int(timeout > 0 and idle >= timeout + GRACE),
    }


def ask(exe: Path, *args: str) -> str:
    """What a read-only mode of the installed helper prints."""
    done = subprocess.run(  # noqa: S603 - the installed helper, fixed arguments
        [str(exe), *args], capture_output=True, text=True, check=False, timeout=60
    )
    return done.stdout.strip()


def report(exe: Path, log: Path) -> int:
    read, look = ask(exe, "desk-blank", "read"), ask(exe, "desk-video", "look")
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.exists() else []
    built = datetime.fromtimestamp(exe.stat().st_mtime)
    for name, value in measure(read, look, lines, built, datetime.now()).items():
        print(f"{name} = {value}")
    print(f"# now: {read} | {look}")
    print(f"# the last minutes recorded, of {len(lines)}:")
    for line in lines[-10:]:
        print(f"# {line}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("exe", type=Path)
    rep.add_argument("log", type=Path)
    args = parser.parse_args(argv)
    return report(args.exe, args.log)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
