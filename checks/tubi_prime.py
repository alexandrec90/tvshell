"""Whether Tubi and Prime Video are on the TV and get watched, for the `tubi-prime` check.

    tiles_in_steam = <how many of the two tiles Steam has>
    prime_addon_enabled = <1 when Kodi has the Amazon add-on enabled>
    services_watched = <how many of the two stayed open two minutes or more>
    failed_opens = <ERROR lines from their launchers>

    python tubi_prime.py <log dir> --kodi <Kodi's data folder> [--since-file <installed exe>]

Only log lines after the installed helper's build time count, and only the last 24 hours.
Stdlib only, as devkit runs it with the machine's Python.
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
WATCHED = timedelta(minutes=2)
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


def watched(log: Iterable[str], since: datetime, now: datetime) -> dict[str, int]:
    """``services_watched`` and ``failed_opens`` from the helper's log. Pure.

    A service is open from its launcher's first line until the launcher says it closed, or
    until any other tile's launcher starts: one TV app is open at a time.
    """
    seen: set[str] = set()
    failed = 0
    service, opened = "", now

    def close(at: datetime) -> None:
        if service and at - opened >= WATCHED:
            seen.add(service)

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
            started = "tubi"
        elif text.startswith("kodi launcher: prime"):
            started = "prime"
        elif re.search(r"launcher: (closed|started|chrome browser pid)", text) or re.match(
            r"kodi launcher: (Kodi (exited|ended|crashed)|\w+ \((starting|Kodi already))", text
        ):
            started = ""
        else:
            continue
        close(at)
        service, opened = started, at
    close(now)
    return {"services_watched": len(seen), "failed_opens": failed}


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
    now = datetime.now()
    since = now - WINDOW
    if args.since_file and args.since_file.exists():
        since = max(since, datetime.fromtimestamp(args.since_file.stat().st_mtime))
    shortcuts = (args.steam / "userdata").glob("*/config/shortcuts.vdf")
    found = {
        "tiles_in_steam": tiles_in_steam(path.read_bytes() for path in shortcuts),
        "prime_addon_enabled": addon_enabled(args.kodi),
        **watched(read(args.logs, "tvshell.old.log", "tvshell.log"), since, now),
    }
    for name, value in found.items():
        print(f"{name} = {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
