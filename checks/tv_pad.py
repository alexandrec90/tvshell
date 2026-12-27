"""Two things the owner asked of the controller on 2026-12-25, read back from their own use of it:
the `tv-home-menu` check (`home`) and the `pad-volume` check (`volume`).

Both read the helper's trace: what the controller holds (`pad`), every focus change as Windows
reports it (`focus`), what has focus and the title of every window over the TV (`tv`), what Steam's
own log said after Home (`home`), and Windows' volume read back before and after each use of the
stick (`volume`). They print, for devkit's `acceptance.py`:

    home_showed_menu = <Homes over Tubi or YouTube after which Steam's menu was up>
    home_showed_menu_in_kodi = <the same over Kodi, where it worked before the owner asked>
    home_without_menu = <Homes over any of the three after which it was not>
    film_not_back = <times the menu closed and the TV app did not get the TV back>

    volume_uses = <uses of Screenshot and the right stick that moved Windows' volume>
    volume_stuck = <uses that did not move it, or that the helper never took up>
    kodi_stick_bindings = <right-stick volume bindings left in Kodi's keymaps>
    steam_screenshot_layouts = <Steam layouts of this controller with a screenshot on the button>

    python tv_pad.py home <log dir> [--since-file <installed exe>]
    python tv_pad.py volume <log dir> --kodi <system keymaps> <own keymaps> --steam <folder> [...]

Home pressed several times within `USE` seconds is one use: nobody presses it five times over a
menu that came up. Home over Kodi with its menu open closes it, which the trace writes like a Home
that did nothing, so in Kodi only the second such use in a row is a fault.

Only lines after the installed helper's build time count, and only the last 24 hours.
Stdlib only, as devkit runs it with the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) (\w+) +(.*)$")
WINDOW = timedelta(hours=24)
USE = timedelta(seconds=5)
PUSH = timedelta(seconds=0.3)  # a push this long moves the volume at least once

CHROME, KODI, STEAM, OTHER = "chrome", "kodi", "steam", "other"
# The helper's own words (BigPictureMenu.Watch and SteamMenu.Follow in helper/TvShell.cs).
MENU_IN_BIG_PICTURE = "Steam's menu is open in Big Picture, which has focus"
MENU_IN_APP = ("left: Steam's menu is in kodi", "focused kodi")
NOT_BACK = "Windows refused to focus the TV app"
VOLUME = re.compile(r"^(-?\d+) -> (-?\d+) %, (\d+) steps up and (\d+) down")

VOLUME_ACTIONS = {"volumeup", "volumedown"}
DIRECTIONS = ("up", "down", "left", "right")
CAPTURE_SHOT = re.compile(r'"button_capture"(?:(?!"button_)[\s\S])*?controller_action SCREENSHOT')


# Chrome on the TV: in a `focus` line, and among the windows a `tv` line lists.
FOCUSED_CHROME = re.compile(r'^(chrome\[\d+\]) "(.*)" on tv (0x[0-9A-F]+)')
CHROME_OVER_TV = re.compile(
    r'\|\| (chrome\[\d+\]) (0x[0-9A-F]+) \S+ "(.*?)" -?\d+,-?\d+ \d+x\d+(?= |$)'
)
# What has focus: `focus <window> on tv 0x1 ...` and `tv focus <window> 0x1 on tv; ...`.
FOCUS_LINE = re.compile(r'^(.+?\[\d+\])(?: ".*")? on (\S+) (0x[0-9A-F]+)')
TV_LINE = re.compile(r"^focus (.+?\[\d+\]) (0x[0-9A-F]+) on (\w+);")


class Windows:
    """Which of the TV's apps has focus, by the trace's `focus` and `tv` lines.

    A tile's Chrome takes focus as "Untitled", and no `focus` line follows when its page gets a
    title: the next `tv` line has it. A window seen once as Tubi or YouTube stays that app, whatever
    title its page takes later; an untitled one is taken for one until it has another title, since
    nothing but a tile opens Chrome on the TV."""

    def __init__(self) -> None:
        self.apps: set[str] = set()
        self.untitled: set[str] = set()
        self.focus = OTHER

    def titled(self, window: str, title: str) -> None:
        if "tubi" in title.lower() or "youtube" in title.lower():
            self.apps.add(window)
        elif title.startswith("Untitled"):
            self.untitled.add(window)
        else:
            self.untitled.discard(window)

    def app(self, process: str, handle: str, where: str) -> str:
        if where != "tv":
            return OTHER
        if f"{process} {handle}" in self.apps | self.untitled:
            return CHROME
        return {"kodi": KODI, "steamwebhelper": STEAM}.get(process.split("[")[0], OTHER)

    def read(self, kind: str, said: str) -> bool:
        """Take in one line of the trace. True when it says what has focus."""
        if kind == "focus":
            if chrome := FOCUSED_CHROME.match(said):
                self.titled(f"{chrome[1]} {chrome[3]}", chrome[2])
            line = FOCUS_LINE.match(said)
            self.focus = self.app(line[1], line[3], line[2]) if line else OTHER
            return True
        if kind != "tv":
            return False
        for process, handle, title in CHROME_OVER_TV.findall(said):
            self.titled(f"{process} {handle}", title)
        line = TV_LINE.match(said)  # none while Windows is between two windows
        if line:
            self.focus = self.app(line[1], line[2], line[3])
        return line is not None


def parsed(lines: Iterable[str]) -> Iterator[tuple[datetime, str, str]]:
    """The trace's lines as time, kind and what was said."""
    for line in lines:
        match = LINE.match(line.rstrip("\n"))
        if match:
            when = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f")
            yield when, match.group(2), match.group(3)


class Homes:
    """The uses of Home over a TV app, and what each brought up."""

    def __init__(self) -> None:
        self.found = dict.fromkeys(
            ("home_showed_menu", "home_showed_menu_in_kodi", "home_without_menu", "film_not_back"),
            0,
        )
        self.windows = Windows()
        self.held = "-"
        self.over: str | None = None
        self.at = datetime.min
        self.steam_front = False
        self.dead_in_kodi = False

    def close(self, shown: bool) -> None:
        """End the use under way, if any."""
        if self.over is None:
            return
        fault = not shown and (self.over == CHROME or self.dead_in_kodi)
        self.dead_in_kodi = self.over == KODI and not shown
        showed = "home_showed_menu_in_kodi" if self.over == KODI else "home_showed_menu"
        self.over = None
        if shown:
            self.found[showed] += 1
        elif fault:
            self.found["home_without_menu"] += 1

    def pad(self, when: datetime, said: str) -> None:
        held = said.split()[-1]
        # Home let go, pressed alone: held with something else it is one of Steam's shortcuts.
        if self.held == "Home" and held == "-" and self.over is None:
            if self.windows.focus in (CHROME, KODI):
                self.over, self.at, self.steam_front = self.windows.focus, when, False
        if held == "-":
            self.held = held
        elif held != "Home" or self.held != "-":
            self.held = held if held == self.held else "others too"  # until everything is let go
        else:
            self.held = held

    def step(self, when: datetime, kind: str, said: str) -> None:
        if self.over is not None and when - self.at > USE:
            self.close(False)
        if kind == "pad":
            self.pad(when, said)
        elif self.windows.read(kind, said):
            self.steam_front = self.steam_front or self.windows.focus == STEAM
            if self.over is not None and self.windows.focus == OTHER:
                self.over = None  # the desk was used meanwhile: not Home's doing
        elif kind == "home":
            if NOT_BACK in said:
                self.found["film_not_back"] += 1
            if self.over == CHROME and said.startswith(MENU_IN_BIG_PICTURE):
                self.close(self.steam_front)
            elif self.over == KODI and said.startswith(MENU_IN_APP):
                self.close(True)


def homes(lines: Iterable[str], since: datetime) -> dict[str, int]:
    """The `home` readings among the trace lines at or after `since`. Pure."""
    uses = Homes()
    for when, kind, said in parsed(lines):
        if when >= since:
            uses.step(when, kind, said)
        else:
            uses.windows.read(kind, said)
    return uses.found


def volumes(lines: Iterable[str], since: datetime) -> dict[str, int]:
    """The `volume` readings among the trace lines at or after `since`. Pure."""
    found = {"volume_uses": 0, "volume_stuck": 0}
    pushed: datetime | None = None  # the stick pushed with Screenshot held, since then
    waiting: datetime | None = None  # such a push that ended, with no `volume` line for it yet
    for when, kind, said in parsed(lines):
        if when < since:
            continue
        if waiting is not None and when - waiting > USE:
            found["volume_stuck"] += 1
            waiting = None
        if kind == "pad":
            held = set(said.split()[-1].split("+"))
            if "Capture" in held and held & {"RS-up", "RS-down"}:
                pushed = pushed or when
            else:
                if pushed is not None and when - pushed >= PUSH:
                    waiting = when
                pushed = None
        elif kind == "volume" and (match := VOLUME.match(said)):
            waiting = None
            before, after, ups, downs = (int(n) for n in match.groups())
            if before != after:
                found["volume_uses"] += 1
            elif (ups > downs and after < 100) or (downs > ups and after > 0):
                found["volume_stuck"] += 1
    return found


def kodi_stick_bindings(folders: Iterable[Path]) -> int:
    """How many directions of the right stick still change Kodi's volume, on any screen, with the
    keymap files of `folders` read over each other in Kodi's order: its own, then the profile's,
    each by name. Held with another button (`hotkey`) is another use of the stick."""
    bound: dict[tuple[str, str], str] = {}
    for folder in folders:
        for path in sorted(folder.glob("*.xml")):
            for screen in ET.parse(path).getroot():  # noqa: S314 - Kodi's own files, on this PC
                for stick in screen.iterfind(
                    "joystick[@profile='game.controller.default']/rightstick"
                ):
                    if stick.get("hotkey") is None:
                        key = (screen.tag.lower(), stick.get("direction", ""))
                        bound[key] = (stick.text or "").strip().lower()
    return sum(1 for action in bound.values() if action in VOLUME_ACTIONS)


def steam_screenshot_layouts(steam: Path) -> int:
    """How many of Steam's layouts for this controller, its templates and the person's own, take a
    screenshot on the Screenshot button."""
    layouts = [
        *(steam / "controller_base/templates").glob("controller_switch_pro*.vdf"),
        *(steam / "steamapps/common/Steam Controller Configs").rglob("controller_switch_pro.vdf"),
    ]
    texts = (path.read_text(encoding="utf-8", errors="replace") for path in layouts)
    return sum(1 for text in texts if CAPTURE_SHOT.search(text))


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


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("what", choices=("home", "volume"))
    parser.add_argument("log_dir", type=Path)
    parser.add_argument("--since-file", type=Path)
    parser.add_argument("--kodi", type=Path, nargs=2, default=[])
    parser.add_argument("--steam", type=Path)
    args = parser.parse_args(argv)
    since = since_of(args.since_file, datetime.now())
    lines = trace_lines(args.log_dir)
    if args.what == "home":
        found = homes(lines, since)
    else:
        found = volumes(lines, since)
        if args.kodi:
            found["kodi_stick_bindings"] = kodi_stick_bindings(args.kodi)
        if args.steam is not None:
            found["steam_screenshot_layouts"] = steam_screenshot_layouts(args.steam)
    for name, value in found.items():
        print(f"{name} = {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
