"""`checks/tv_pad.py`: the measurement behind the `tv-home-menu` and `pad-volume` checks."""

from __future__ import annotations

import importlib.util
import os
import sys
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tvshell import kodi_keymap

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("tv_pad_check", REPO / "checks" / "tv_pad.py")
assert spec and spec.loader
tv_pad = importlib.util.module_from_spec(spec)
sys.modules["tv_pad_check"] = tv_pad
spec.loader.exec_module(tv_pad)

START = datetime(2026, 12, 25, 15, 0)
TUBI = 'focus chrome[25892] "ott-vizio.tubitv.com - Google Chrome" on tv 0x20B3C'
YOUTUBE = 'focus chrome[1] "YouTube on TV - Google Chrome" on tv 0x1'
KODI = 'focus kodi[2] "Kodi" on tv 0x2'
BIG_PICTURE = 'focus steamwebhelper[28052] "Steam Big Picture Mode" on tv 0x290A52'
DESK = "focus chrome[15476] on desk 0x60A90"
OPEN = f"home  {tv_pad.MENU_IN_BIG_PICTURE}"
DEAD = "home  left: Steam showed no overlay within 2 s (a menu closing)"
IN_KODI = "home  left: Steam's menu is in kodi[2] 0x2 on tv, which has focus"
END = "tv    the end"


def trace(*steps: tuple[float, str]) -> list[str]:
    """Trace lines, each at its seconds after START."""
    return [
        f"{START + timedelta(seconds=at):%Y-%m-%d %H:%M:%S}.{round(at % 1 * 1000):03d} {said}"
        for at, said in steps
    ]


def home(at: float) -> list[tuple[float, str]]:
    return [(at, "pad   full Home"), (at + 0.1, "pad   full -")]


def homes(*steps: tuple[float, str]) -> tuple[int, int, int]:
    found = tv_pad.homes(trace(*steps, (600, END)), START)
    return found["home_showed_menu"], found["home_without_menu"], found["film_not_back"]


def in_kodi(*steps: tuple[float, str]) -> int:
    return tv_pad.homes(trace(*steps, (600, END)), START)["home_showed_menu_in_kodi"]


@pytest.mark.parametrize("app", [TUBI, YOUTUBE])
def test_the_owners_dead_home(app):
    # 2026-12-25 15:09:53 over Tubi: pressed again and again, and nothing came up.
    presses = [*home(1), (3, DEAD), *home(2.4), (4.4, DEAD)]
    assert homes((0, app), *sorted(presses)) == (0, 1, 0)


def tv(focus: str, *windows: tuple[str, str]) -> str:
    """A `tv` line: what has focus, then the windows over the TV as (window, title)."""
    places = [f'{who} Chrome_WidgetWin_1 "{title}" -3200,0 1280x768' for who, title in windows]
    on_top = "on top x; picture black; overlay process not running"
    return " || ".join([f"tv    focus {focus}; {on_top}", *places]) + " | helper: game on tv"


# 2026-12-25 21:06:23: a tile's window takes focus before its page has a title, and only the `tv`
# lines ever say what it became.
FRESH = 'focus chrome[12264] "Untitled - Google Chrome" on tv 0x3206A6 Chrome_WidgetWin_1'
WINDOW = "chrome[12264] 0x3206A6"


def named(title: str) -> str:
    return tv(f"{WINDOW} on tv", (WINDOW, f"{title} - Google Chrome"))


@pytest.mark.parametrize("title", ["ott-vizio.tubitv.com", "YouTube on TV"])
def test_home_after_a_fresh_launch(title):
    launch = [(0, FRESH), (0.3, named("Untitled")), (1.3, named(title))]
    assert homes(*launch, *home(7), (9, DEAD)) == (0, 1, 0)
    assert homes(*launch, *home(7), (7.4, BIG_PICTURE), (9, OPEN)) == (1, 0, 0)


def test_home_before_the_page_has_a_title():
    assert homes((0, FRESH), *home(0.2), (2.5, DEAD)) == (0, 1, 0)


def test_a_window_stays_the_app_whatever_title_its_page_takes():
    steps = [(0, FRESH), (1, named("ott-vizio.tubitv.com")), (2, named("Casino"))]
    assert homes(*steps, *home(7), (9, DEAD)) == (0, 1, 0)


def test_another_chrome_window_on_the_tv_is_no_tv_app():
    assert homes((0, FRESH), (1, named("A document")), *home(7), (9, DEAD)) == (0, 0, 0)
    # Nor is one in front of Tubi.
    other = ("chrome[5] 0x9", "A document - Google Chrome")
    both = tv("chrome[5] 0x9 on tv", other, (WINDOW, "ott-vizio.tubitv.com - Google Chrome"))
    assert homes((0, both), *home(7), (9, DEAD)) == (0, 0, 0)


def test_the_app_had_focus_as_the_helper_started():
    # A deploy with Tubi open: no focus change to report, so only the `tv` line says so.
    assert homes((0, named("ott-vizio.tubitv.com")), *home(7), (9, DEAD)) == (0, 1, 0)
    kodi = tv("kodi[2] 0x2 on tv")
    assert in_kodi((0, kodi), *home(1), (1.5, IN_KODI)) == 1


def test_a_launch_before_the_install_is_remembered():
    lines = trace((0, FRESH), (1, named("YouTube on TV")), *home(60), (62, DEAD), (90, END))
    assert tv_pad.homes(lines, START + timedelta(seconds=30))["home_without_menu"] == 1


def test_a_tv_line_with_the_desk_in_use_ends_the_use():
    desk = tv("Code[7] 0x7 on desk", (WINDOW, "ott-vizio.tubitv.com - Google Chrome"))
    launch = [(0, FRESH), (1, named("ott-vizio.tubitv.com"))]
    assert homes(*launch, *home(7), (8, desk)) == (0, 0, 0)
    switching = tv("no window", (WINDOW, "ott-vizio.tubitv.com - Google Chrome"))
    assert homes(*launch, *home(7), (8, switching)) == (0, 1, 0)


def test_the_menu_in_big_picture_with_focus():
    assert homes((0, TUBI), *home(1), (1.5, BIG_PICTURE), (1.8, OPEN), (4, TUBI)) == (1, 0, 0)


def test_a_menu_steam_opened_unseen_does_not_count():
    assert homes((0, TUBI), *home(1), (1.8, OPEN)) == (0, 1, 0)


def test_home_with_big_picture_in_front_is_no_use():
    assert homes((0, BIG_PICTURE), *home(1), (3, DEAD)) == (0, 0, 0)


def test_home_held_with_something_else_is_no_use():
    chord = [(1, "pad   full Home"), (1.5, "pad   full Home+LS-up"), (2, "pad   full Home")]
    assert homes((0, TUBI), *chord, (2.1, "pad   full -"), (4, DEAD)) == (0, 0, 0)


def test_the_desk_used_meanwhile_is_no_use():
    assert homes((0, TUBI), *home(1), (2, DESK)) == (0, 0, 0)


def test_kodi_opening_then_closing_its_menu():
    steps = [*home(1), (1.5, IN_KODI), *home(10), (12.1, DEAD), *home(20), (20.5, IN_KODI)]
    assert in_kodi((0, KODI), *steps) == 2
    # and is no proof of Home over Tubi: one such press used to pass the check
    assert homes((0, KODI), *steps) == (0, 0, 0)


def test_kodi_with_no_menu_twice_running_is_the_fault():
    assert homes((0, KODI), *home(1), (3, DEAD), *home(10), (12, DEAD)) == (0, 1, 0)


def test_a_film_not_given_back():
    said = "home  Steam's menu closed, but Windows refused to focus the TV app"
    assert homes((0, BIG_PICTURE), (1, said)) == (0, 0, 1)


def test_homes_before_the_install_do_not_count():
    lines = trace((0, TUBI), *home(1), (3, DEAD), (60, END))
    assert not any(tv_pad.homes(lines, START + timedelta(seconds=30)).values())


def push(at: float, seconds: float, held: str = "Capture+RS-up") -> list[tuple[float, str]]:
    return [(at, f"pad   full {held}"), (at + seconds, "pad   full Capture")]


@pytest.mark.parametrize(
    ("steps", "uses", "stuck", "why"),
    [
        ([*push(1, 1), (2.3, "volume 34 -> 52 %, 9 steps up and 0 down, focus x")], 1, 0, "moved"),
        ([*push(1, 1), (2.3, "volume 34 -> 34 %, 9 steps up and 0 down, focus x")], 0, 1, "stuck"),
        ([*push(1, 1), (2.3, "volume 100 -> 100 %, 9 steps up and 0 down, focus x")], 0, 0, "full"),
        ([*push(1, 1), (2.3, "volume 0 -> 0 %, 0 steps up and 9 down, focus x")], 0, 0, "silent"),
        ([*push(1, 1), (2.3, "volume 34 -> 34 %, 4 steps up and 4 down, focus x")], 0, 0, "back"),
        (push(1, 1), 0, 1, "never taken up, as the owner's pushes at 19:13 that day"),
        (push(1, 0.1), 0, 0, "a brush of the stick"),
        (push(1, 1, "RS-up"), 0, 0, "without Screenshot"),
    ],
)
def test_volumes(steps, uses, stuck, why):
    found = tv_pad.volumes(trace(*steps, (60, END)), START)
    assert (found["volume_uses"], found["volume_stuck"]) == (uses, stuck), why


KODIS_OWN = """<keymap><global><joystick profile="game.controller.default">
<a>Select</a>
<rightstick direction="left">VolumeDown</rightstick>
<rightstick direction="right">VolumeUp</rightstick>
<rightstick direction="up">VolumeUp</rightstick>
<rightstick direction="down">VolumeDown</rightstick>
</joystick></global><FullscreenGame><joystick profile="game.controller.default">
<rightstick direction="up" hotkey="back">VolumeUp</rightstick>
</joystick></FullscreenGame></keymap>"""


def test_kodis_stick_is_read_as_kodi_does(tmp_path):
    system, profile = tmp_path / "system", tmp_path / "userdata"
    system.mkdir()
    profile.mkdir()
    (system / "joystick.xml").write_text(KODIS_OWN, encoding="utf-8")
    assert tv_pad.kodi_stick_bindings([system, profile / "keymaps"]) == 4
    kodi_keymap.ensure(profile)
    assert tv_pad.kodi_stick_bindings([system, profile / "keymaps"]) == 0


def test_steams_layouts(tmp_path):
    folder = tmp_path / "controller_base/templates"
    folder.mkdir(parents=True)
    shot = '"button_capture" { "binding" "controller_action SCREENSHOT" }'
    (folder / "controller_switch_pro_wasd.vdf").write_text(shot, encoding="utf-8")
    (folder / "controller_switch_pro_x.vdf").write_text(
        '"button_capture" { "binding" "x" } "button_a" { "controller_action SCREENSHOT" }',
        encoding="utf-8",
    )
    (folder / "controller_ps5.vdf").write_text(shot, encoding="utf-8")
    assert tv_pad.steam_screenshot_layouts(tmp_path) == 1


def test_since_of(tmp_path):
    day_ago = START - timedelta(hours=24)
    assert tv_pad.since_of(tmp_path / "missing.exe", START) == day_ago
    installed = tmp_path / "TvShell.exe"
    installed.write_bytes(b"")
    built = START - timedelta(hours=1)
    os.utime(installed, (built.timestamp(), built.timestamp()))
    assert tv_pad.since_of(installed, START) == built


@pytest.mark.parametrize(("name", "what"), [("tv-home-menu", "home"), ("pad-volume", "volume")])
def test_the_check_bounds_what_the_script_prints(name, what, tmp_path, capsys):
    check = tomllib.loads((REPO / "checks" / f"{name}.toml").read_text(encoding="utf-8"))
    assert f'tv_pad.py" {what} ' in check["run"][0]
    more = ["--kodi", str(tmp_path), str(tmp_path), "--steam", str(tmp_path)]
    assert tv_pad.main([what, str(tmp_path), *(more if what == "volume" else [])]) == 0
    printed = {line.split(" = ")[0] for line in capsys.readouterr().out.splitlines()}
    # Kodi's menus are for the reader: they never made the case, nor may they
    assert printed - set(check["measure"]) <= {"home_showed_menu_in_kodi"}
    assert set(check["measure"]) <= printed
    assert "min" in check["measure"][check["case"]]


def test_the_helper_writes_the_lines_the_script_counts():
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    for words in (tv_pad.MENU_IN_BIG_PICTURE, tv_pad.NOT_BACK, '" steps up and "'):
        assert words in source, f"the helper never traces {words!r}"
