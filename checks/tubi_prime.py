"""Whether Tubi and Prime Video are on the TV and get watched, for the `tubi-prime` check.

    tiles_in_steam = <how many of the two tiles Steam has>
    prime_addon_enabled = <1 when Kodi has the Amazon add-on enabled>
    services_watched = <how many of the two played a title for five minutes or more>
    failed_opens = <ERROR lines from their launchers>

Unbounded, for the reader: `tubi_minutes_played`, `prime_minutes_played`, and
`minutes_open_not_playing` (a title open but paused, or not playing at all).

    python tubi_prime.py <log dir> --kodi <Kodi's data folder> [--since-file <installed exe>]

What played is in `tv-watch.log`, which the installed helper writes once a minute while a title
is open (`TvWatch` in helper/TvShell.cs): on Tubi, its player page is showing and its browser is
making sound; on Prime Video, Kodi has a video of the Amazon add-on and its position moves. The
picture itself is not read: a film under DRM reads as black from the screen while it plays. All
of that log counts, so the two may be watched on different days.

For `failed_opens` only log lines after the installed helper's build time count, and only the
last 24 hours. Stdlib only, as devkit runs it with the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from collections.abc import Iterable
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

TILES = ("Tubi", "Prime Video")
ADDON = "plugin.video.amazon-test"
LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) (\w+) +(\S+)\[(\d+)\] (.*)$")
SERVICES = ("tubi", "prime")
MINUTE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d):\d\d service=(tubi|prime) playing=([01]) ")
# Longer than a trailer or the adverts before a film.
WATCHED_MINUTES = 5
WINDOW = timedelta(hours=24)


def tiles_in_steam(shortcuts: Iterable[bytes]) -> int:
    """How many of ``TILES`` the binary ``shortcuts.vdf`` files name. Pure."""
    data = b"".join(shortcuts).lower()
    return sum(b"\x01appname\0" + name.lower().encode() + b"\0" in data for name in TILES)


def addon_enabled(kodi: Path) -> int:
    """1 when Kodi's newest add-on database has the Amazon add-on enabled, else 0."""
    found = sorted(
        (kodi / "userdata" / "Database").glob("Addons*.db"),
        key=lambda p: int(re.sub(r"\D", "", p.stem) or 0),
    )
    if not found:
        return 0
    with closing(sqlite3.connect(f"{found[-1].as_uri()}?mode=ro", uri=True)) as db:
        row = db.execute("SELECT enabled FROM installed WHERE addonID = ?", (ADDON,)).fetchone()
    return int(bool(row and row[0]))


def watched(log: Iterable[str]) -> dict[str, int]:
    """The readings of ``tv-watch.log``, one line per service and minute with a title open. Pure."""
    playing = dict.fromkeys(SERVICES, 0)
    not_playing = 0
    minutes = {(line[1], line[2], line[3]) for line in map(MINUTE.match, log) if line}
    for _, service, plays in minutes:
        if plays == "1":
            playing[service] += 1
        else:
            not_playing += 1
    return {
        "services_watched": sum(count >= WATCHED_MINUTES for count in playing.values()),
        **{f"{service}_minutes_played": count for service, count in playing.items()},
        "minutes_open_not_playing": not_playing,
    }


def failed_opens(log: Iterable[str], since: datetime) -> int:
    """ERROR lines of the two services' launchers in the helper's log. Pure.

    A service is open from its launcher's first line until the launcher says it closed, or
    until any other tile's launcher starts: one TV app is open at a time.
    """
    failed = 0
    service = ""
    for raw in log:
        line = LINE.match(raw.rstrip("\n"))
        if not line:
            continue
        at = datetime.strptime(line[1], "%Y-%m-%d %H:%M:%S.%f")
        text = line[5]
        if at < since or " launcher: " not in text:
            continue
        if line[2] == "ERROR" and (text.startswith("tubi ") or service == "prime"):
            failed += 1
            continue
        if "launcher: chrome browser pid" in text and text.startswith("tubi "):
            service = "tubi"
        elif text.startswith("kodi launcher: prime"):
            service = "prime"
        elif re.search(r"launcher: (closed|started|chrome browser pid)", text) or re.match(
            r"kodi launcher: (Kodi (exited|ended|crashed)|\w+ \((starting|Kodi already))", text
        ):
            service = ""
    return failed


def read(folder: Path, *names: str) -> list[str]:
    lines: list[str] = []
    for name in names:
        path = folder / name
        if path.exists():
            lines += path.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path)
    parser.add_argument("--kodi", type=Path, required=True)
    parser.add_argument("--since-file", type=Path)
    parser.add_argument("--steam", type=Path, default=Path("C:/Program Files (x86)/Steam"))
    args = parser.parse_args(argv)
    since = datetime.now() - WINDOW
    if args.since_file and args.since_file.exists():
        since = max(since, datetime.fromtimestamp(args.since_file.stat().st_mtime))
    shortcuts = (args.steam / "userdata").glob("*/config/shortcuts.vdf")
    found = {
        "tiles_in_steam": tiles_in_steam(path.read_bytes() for path in shortcuts),
        "prime_addon_enabled": addon_enabled(args.kodi),
        **watched(read(args.logs, "tv-watch.log")),
        "failed_opens": failed_opens(read(args.logs, "tvshell.old.log", "tvshell.log"), since),
    }
    for name, value in found.items():
        print(f"{name} = {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
