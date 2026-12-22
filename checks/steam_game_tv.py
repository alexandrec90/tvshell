"""Which display a Steam game plays on, for the `steam-game-tv` check.

A game started from Big Picture on the TV opened on the primary Dell (2026-12-21). This reads
the helper's trace, where `focus` lines give the focused window's process, handle, display and
size and `tv` lines say where that window is at each later change, and prints:

    steam_game_on_tv = <game windows on the TV a minute after they first showed>
    steam_game_on_desk = <game windows still on a desk monitor then>

    python steam_game_tv.py <log dir> [--since-file <installed exe>]

A Steam game is a process whose exe lies in a Steam library's `steamapps/common`. Its launcher
does too, so only a window at least as large as the TV counts. One the owner sent to the desk
(Ctrl+Alt+T, the tray) counts for neither. Only lines after the installed helper's build time
count, and only the last 24 hours. Stdlib only, as devkit runs it with the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) (\w+) +(.*)$")
# focus thegame[12] on desk 0x90C9E Some Class {X=0,Y=0,Width=1920,Height=1200}, event ...
FOCUS = re.compile(
    r"^(.+?)\[(\d+)\] on (\S+) (0x[0-9A-F]+) .*\{X=-?\d+,Y=-?\d+,Width=(\d+),Height=(\d+)\}"
)
# tv    focus thegame[12] 0x90C9E on desk; on top ...
SEEN = re.compile(r"^focus (.+?)\[(\d+)\] (0x[0-9A-F]+) on (\w+);")
SENT_TO_DESK = re.compile(r"game screen -> desk \((?:Ctrl\+Alt\+T|tray)\)")
LIBRARY = re.compile(r'"path"\s+"([^"]+)"')

TV_WIDTH, TV_HEIGHT = 1280, 768
SETTLED = timedelta(seconds=60)
# A window seen on the desk only as it opened may have been moved since with no line to say so.
STILL_THERE = timedelta(seconds=5)
WINDOW = timedelta(hours=24)


def when(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f")


def steam_games(steam: Path) -> set[str]:
    """The lower-case name, without .exe, of every program in Steam's library folders."""
    roots = {steam}
    listed = steam / "steamapps" / "libraryfolders.vdf"
    if listed.exists():
        text = listed.read_text(encoding="utf-8", errors="replace")
        roots |= {Path(p.replace("\\\\", "\\")) for p in LIBRARY.findall(text)}
    return {
        exe.stem.lower() for root in roots for exe in (root / "steamapps" / "common").rglob("*.exe")
    }


def report(
    trace: Iterable[str], log: Iterable[str], games: set[str], since: datetime
) -> dict[str, int]:
    """The two readings. Pure."""
    sent = [
        when(line[:23])
        for line in log
        if SENT_TO_DESK.search(line) and re.match(r"\d{4}-\d\d-\d\d ", line)
    ]
    windows: dict[tuple[str, str], list[tuple[datetime, str]]] = {}
    for raw in trace:
        line = LINE.match(raw.rstrip("\n"))
        if not line or line[2] not in ("focus", "tv"):
            continue
        at = when(line[1])
        if at < since:
            continue
        if line[2] == "focus":
            hit = FOCUS.match(line[3])
            if not hit or hit[1].lower() not in games:
                continue
            key = (hit[2], hit[4])
            if key in windows or (int(hit[5]) >= TV_WIDTH and int(hit[6]) >= TV_HEIGHT):
                windows.setdefault(key, []).append((at, hit[3]))
        else:
            hit = SEEN.match(line[3])
            if hit and (hit[2], hit[3]) in windows:
                windows[hit[2], hit[3]].append((at, hit[4]))
    found = {"steam_game_on_tv": 0, "steam_game_on_desk": 0}
    for seen in windows.values():
        first = seen[0][0]
        if any(first <= at <= first + SETTLED for at in sent):
            continue
        placed = [s for s in seen if s[0] <= first + SETTLED and s[1] in ("tv", "desk")]
        if not placed:
            continue
        at, where = placed[-1]
        if where == "tv":
            found["steam_game_on_tv"] += 1
        elif at - first >= STILL_THERE:
            found["steam_game_on_desk"] += 1
    return found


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
    parser.add_argument("--since-file", type=Path)
    parser.add_argument("--steam", type=Path, default=Path("C:/Program Files (x86)/Steam"))
    args = parser.parse_args(argv)
    since = datetime.now() - WINDOW
    if args.since_file and args.since_file.exists():
        since = max(since, datetime.fromtimestamp(args.since_file.stat().st_mtime))
    found = report(
        read(args.logs, "trace.old.log", "trace.log"),
        read(args.logs, "tvshell.old.log", "tvshell.log"),
        steam_games(args.steam),
        since,
    )
    for name, value in found.items():
        print(f"{name} = {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
