"""After Home, the app Steam opened its menu in gets focus (``SteamMenu``).

Where Steam opens its menu cannot be predicted. On 2026-11-28 20:51 it opened in the game behind
a Kodi in front; on 2026-11-29 11:31, after Live TV had been chosen in that menu, it opened in
Kodi, and the helper, sure it was the game, focused the game: the menu showed and nothing reached
it. So the helper reads the overlay Steam's ``webhelper.txt`` says it showed and focuses the app
that overlay serves. Tested through ``steam-overlay-shown <file>``,
``steam-overlay-target <command line>`` and ``steam-menu-follow <log> <from> <x> <y> <w> <h>``.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys

import pytest

COVERS = (
    "SteamMenu.ShownOverlay",
    "SteamMenu.OverlayTarget",
    "SteamMenu.Follow",
    "SteamMenu.ShownCli",
    "SteamMenu.TargetCli",
    "SteamMenu.FollowCli",
    "mode:steam-overlay-shown",
    "mode:steam-overlay-target",
    "mode:steam-menu-follow",
    "SteamMenu.MenuOpen",
    "SteamMenu.SteamLog",
    "SteamMenu.OverlaysOf",
    "SteamMenu.OpenFor",
    "SteamMenu.OpenCli",
    "SteamMenu.OpenForCli",
    "mode:steam-menu-open",
    "mode:steam-menu-open-for",
    "SteamMenu.MenuOverlays",
    "SteamMenu.OpenOverlay",
)

USAGE = 254
# Steam's own lines, 2026-11-29 11:31:04: the menu shown in Kodi's overlay (uid40764).
KODI_SHOWN = (
    "[2026-11-29 11:31:04] gamepadoverlay_uid40764-'SP Overlay': WasHidden 0: (0, 0) 1280x768\n"
)
KODI_HIDDEN = (
    "[2026-11-29 11:31:06] gamepadoverlay_uid40764-'SP Overlay': WasHidden 1: (0, 0) 1280x768\n"
)
GAME_SHOWN = (
    "[2026-11-28 20:51:50] gamepadoverlay_uid18252-'SP Overlay': WasHidden 0: (0, 0) 1280x768\n"
)
NOISE = "[2026-11-29 11:31:04] MainMenu_uid306-'MainMenu_u': WasHidden 0: (0, 0) 1280x769\n"


def run(exe, *args: str) -> tuple[int, str]:
    done = subprocess.run(  # noqa: S603 - our own build
        [str(exe), *args], capture_output=True, text=True, check=False, timeout=60
    )
    return done.returncode, done.stdout.strip()


def shown(exe, tmp_path, text: str) -> tuple[int, str]:
    log = tmp_path / "webhelper.txt"
    log.write_text(text, encoding="utf-8")
    return run(exe, "steam-overlay-shown", str(log))


def test_the_menu_shown_in_kodi_is_found_in_kodi(exe, tmp_path):
    # Regression (2026-11-29 11:31): Steam showed its menu in Kodi; the helper focused the game.
    assert shown(exe, tmp_path, NOISE + KODI_SHOWN + NOISE) == (0, "40764")


@pytest.mark.parametrize(
    ("text", "want", "why"),
    [
        (GAME_SHOWN, "18252", "the menu in the game behind Kodi (2026-11-28 20:51)"),
        (KODI_SHOWN + KODI_HIDDEN, "0", "the menu closed again: nothing to follow"),
        (KODI_HIDDEN + GAME_SHOWN, "18252", "the last overlay line decides"),
        (NOISE, "0", "Steam's main menu is not an app's overlay"),
        ("", "0", "nothing written since the press"),
    ],
)
def test_shown_overlay(exe, tmp_path, text, want, why):
    assert shown(exe, tmp_path, text) == (0, want), why


@pytest.mark.parametrize(
    ("command_line", "want"),
    [
        (
            '"C:\\Program Files (x86)\\Steam\\gameoverlayui64.exe" -pid 40380 -steampid 23524 '
            "-manuallyclearframes 0 -gameid 13333507330860384256",
            "40380",
        ),
        ('"gameoverlayui64.exe" -steampid 23524', "0"),
        ("", "0"),
    ],
)
def test_overlay_target(exe, command_line, want):
    assert run(exe, "steam-overlay-target", command_line) == (0, want)


TV = ("-32000", "-32000", "10", "10")  # a rectangle no window is centred in


def test_follow_with_nothing_shown_leaves_focus_alone(exe, tmp_path):
    log = tmp_path / "webhelper.txt"
    log.write_text(KODI_SHOWN, encoding="utf-8")
    code, said = run(exe, "steam-menu-follow", str(log), "-1", *TV)
    assert code == 0
    assert said.startswith("left: Steam showed no overlay"), said


def test_follow_finds_the_overlays_app_and_its_window(exe, tmp_path):
    # A stand-in overlay: a process whose command line names this test's process as its app.
    overlay = subprocess.Popen(  # noqa: S603 - this interpreter
        [sys.executable, "-c", "import time; time.sleep(60)", "-pid", str(os.getpid())]
    )
    try:
        log = tmp_path / "webhelper.txt"
        log.write_text(
            NOISE + f"[x] gamepadoverlay_uid{overlay.pid}-'SP Overlay': WasHidden 0: (0, 0) 1x1\n",
            encoding="utf-8",
        )
        code, said = run(exe, "steam-menu-follow", str(log), "0", *TV)
        assert code == 0
        assert said == (
            f"left: Steam's menu is in overlay {overlay.pid} for pid {os.getpid()}, "
            "which has no window on the TV"
        )
    finally:
        overlay.kill()


def test_follow_an_off_tv_app_with_no_window_says_so(exe, tmp_path):
    # The game on the desk (2026-12-09 22:23:31): its window anywhere will do. This stand-in has
    # none, so Follow says so instead of focusing something else.
    overlay_app = 999999  # no such process, so no window anywhere
    overlay = subprocess.Popen(  # noqa: S603 - this interpreter
        [sys.executable, "-c", "import time; time.sleep(60)", "-pid", str(overlay_app)]
    )
    try:
        log = tmp_path / "webhelper.txt"
        log.write_text(
            f"[x] gamepadoverlay_uid{overlay.pid}-'SP Overlay': WasHidden 0: (0, 0) 1x1\n",
            encoding="utf-8",
        )
        code, said = run(exe, "steam-menu-follow", str(log), "0", *TV, str(overlay_app))
        assert code == 0
        assert said.endswith("which has no window at all"), said
    finally:
        overlay.kill()


# Steam's own lines, 2026-12-09: the menu shown in the game's overlay (uid27240) at 22:25:02,
# Kodi's (uid18200) hidden after it, and the game's hidden only at 22:26:35. In between, the
# game was moved to the desk with its menu open and every press went to Kodi.
GAME_MENU = (
    "[2026-12-09 22:25:00] gamepadoverlay_uid27240-'SP Overlay': WasHidden 1: (0, 0) 1280x768\n"
    "[2026-12-09 22:25:02] gamepadoverlay_uid27240-'SP Overlay': WasHidden 0: (0, 0) 1280x768\n"
    "[2026-12-09 22:25:05] gamepadoverlay_uid18200-'SP Overlay': WasHidden 1: (0, 0) 1280x768\n"
)
GAME_MENU_CLOSED = (
    "[2026-12-09 22:26:35] gamepadoverlay_uid27240-'SP Overlay': WasHidden 1: (0, 0) 1920x1200\n"
)

OPEN, CLOSED = 1, 0


@pytest.mark.parametrize(
    ("text", "overlay", "want", "why"),
    [
        (GAME_MENU, "27240", OPEN, "the game's menu, open when the game went to the desk"),
        (GAME_MENU, "18200", CLOSED, "Kodi's overlay hid its menu"),
        (GAME_MENU + GAME_MENU_CLOSED, "27240", CLOSED, "the game's menu closed again"),
        (NOISE, "27240", CLOSED, "no line of that overlay"),
        ("", "27240", CLOSED, "an empty log"),
    ],
)
def test_menu_open(exe, tmp_path, text, overlay, want, why):
    log = tmp_path / "webhelper.txt"
    log.write_text(text, encoding="utf-8")
    assert run(exe, "steam-menu-open", str(log), overlay)[0] == want, why


@pytest.mark.parametrize("args", [(), ("a",), ("a", "x")])
def test_menu_open_usage(exe, tmp_path, args):
    assert run(exe, "steam-menu-open", *args)[0] == USAGE


def test_menu_open_unreadable_file(exe, tmp_path):
    assert run(exe, "steam-menu-open", str(tmp_path / "missing.txt"), "1")[0] == USAGE


@pytest.mark.parametrize(("closed", "want"), [(False, OPEN), (True, CLOSED)])
def test_open_for_finds_the_apps_overlay_in_the_log(exe, tmp_path, closed, want):
    # A stand-in overlay whose command line names this test's process as its app.
    overlay = subprocess.Popen(  # noqa: S603 - this interpreter
        [sys.executable, "-c", "import time; time.sleep(60)", "-pid", str(os.getpid())]
    )
    try:
        log = tmp_path / "webhelper.txt"
        line = "[x] gamepadoverlay_uid{}-'SP Overlay': WasHidden {}: (0, 0) 1x1\n"
        text = NOISE + line.format(overlay.pid, 0) + (line.format(overlay.pid, 1) if closed else "")
        log.write_text(text, encoding="utf-8")
        assert run(exe, "steam-menu-open-for", str(log), str(os.getpid()))[0] == want
    finally:
        overlay.kill()


def test_open_for_an_app_with_no_overlay_is_closed(exe, tmp_path):
    log = tmp_path / "webhelper.txt"
    log.write_text(GAME_MENU, encoding="utf-8")
    assert run(exe, "steam-menu-open-for", str(log), "999999")[0] == CLOSED


@pytest.mark.parametrize("args", [(), ("a",), ("a", "x")])
def test_open_for_usage(exe, args):
    assert run(exe, "steam-menu-open-for", *args)[0] == USAGE


def test_follow_steams_own_log_never_fails(exe):
    code, said = run(exe, "steam-menu-follow", "-", "-1", *TV)
    assert code == 0
    assert said.startswith("left: "), said


@pytest.mark.parametrize("mode", ["steam-overlay-shown", "steam-overlay-target"])
@pytest.mark.parametrize("args", [(), ("a", "b")])
def test_overlay_cli_usage(exe, mode, args):
    assert run(exe, mode, *args)[0] == USAGE


def test_overlay_shown_unreadable_file(exe, tmp_path):
    assert run(exe, "steam-overlay-shown", str(tmp_path / "missing.txt"))[0] == USAGE


# Steam's own lines, 2026-12-11: the game's overlay (uid27936) and the views inside it, popup 45.
# Its 'SP Overlay' stayed shown from 16:39:36 (BackWhenTV picked in its menu) to 16:51:30, so Home
# over BackWhenTV at 16:40:10 wrote only its MainMenu view's line: the menu opened in the game,
# behind BackWhenTV, and the helper, waiting for an 'SP Overlay' line, saw nothing.
def game_overlay_created(pid: int) -> str:
    return (
        "[2026-12-11 16:37:51] SP Shared JS Context-'SharedJSCo': CreatingPopup "
        f"name:gamepadoverlay_uid{pid} browser:2883596 parent:0 pid:{pid} type:0 flags:4354: "
        f"(0.00, 0.00) 1919.82x1199.52: url:about:blank?createflags=4354&pid={pid}\n"
        "[2026-12-11 16:37:51] SP Shared JS Context-'SharedJSCo': CreatingViewPopup 16 "
        "name:MainMenu_uid45 browser:2883596 popup:2949137 type:0: "
        "url:about:blank?browserviewpopup=1&requestid=16&parentpopup=45\n"
        "[2026-12-11 16:37:51] SP Shared JS Context-'SharedJSCo': CreatingViewPopup 17 "
        "name:QuickAccess_uid45 browser:2883596 popup:2949137 type:0: "
        "url:about:blank?browserviewpopup=1&requestid=17&parentpopup=45\n"
        # Big Picture's own menu: a view of a browser no game overlay has.
        "[2026-12-11 03:03:08] SP Shared JS Context-'SharedJSCo': CreatingViewPopup 2 "
        "name:MainMenu_uid17 browser:65536 popup:1114127 type:6: url:about:blank\n"
        f"[2026-12-11 16:39:36] gamepadoverlay_uid{pid}-'SP Overlay': WasHidden 0: (0, 0) 1280x768\n"
        "[2026-12-11 16:39:38] MainMenu_uid45-'MainMenu_u': WasHidden 1: (0, 0) 1280x769\n"
    )


MENU_IN_GAME = "[2026-12-11 16:40:10] MainMenu_uid45-'MainMenu_u': WasHidden 0: (0, 0) 1280x769\n"
MENU_IN_GAME_HIDDEN = (
    "[2026-12-11 16:40:12] MainMenu_uid45-'MainMenu_u': WasHidden 1: (0, 0) 1280x769\n"
)
BIG_PICTURE_MENU = (
    "[2026-12-11 16:40:52] MainMenu_uid17-'MainMenu_u': WasHidden 0: (0, 0) 236x769\n"
)


@pytest.mark.parametrize(
    ("after", "want", "why"),
    [
        (MENU_IN_GAME, "27936", "the menu view shown inside the game's overlay (16:40:10)"),
        (MENU_IN_GAME + MENU_IN_GAME_HIDDEN, "0", "the menu view hid again"),
        (BIG_PICTURE_MENU, "0", "Big Picture's own menu is no app's overlay"),
        (MENU_IN_GAME_HIDDEN + MENU_IN_GAME, "27936", "the last line of the overlay decides"),
    ],
)
def test_a_menu_view_names_its_overlay(exe, tmp_path, after, want, why):
    # Regression (2026-12-11 16:40:10): Home over BackWhenTV opened the menu in the game behind it.
    assert shown(exe, tmp_path, game_overlay_created(27936) + after) == (0, want), why


def test_follow_finds_the_menu_opened_in_an_overlay_already_shown(exe, tmp_path):
    # Regression (2026-12-11 16:40:10): only the menu view's line came after the press.
    overlay = subprocess.Popen(  # noqa: S603 - this interpreter
        [sys.executable, "-c", "import time; time.sleep(60)", "-pid", str(os.getpid())]
    )
    try:
        log = tmp_path / "webhelper.txt"
        before = game_overlay_created(overlay.pid)
        log.write_text(before + MENU_IN_GAME, encoding="utf-8")
        start = str(len(before.encode("utf-8")))
        code, said = run(exe, "steam-menu-follow", str(log), start, *TV)
        assert code == 0
        assert said == (
            f"left: Steam's menu is in overlay {overlay.pid} for pid {os.getpid()}, "
            "which has no window on the TV"
        )
    finally:
        overlay.kill()


def test_follow_goes_to_the_game_whose_steam_ui_is_left_open(exe, tmp_path):
    # Regression (2026-12-11 16:42:03): Home over YouTube wrote nothing at all, while Steam's UI
    # stayed open in the game behind it since 16:39:36. The menu is there, so the game is followed.
    overlay = subprocess.Popen(  # noqa: S603 - this interpreter
        [sys.executable, "-c", "import time; time.sleep(60)", "-pid", str(os.getpid())]
    )
    try:
        log = tmp_path / "webhelper.txt"
        log.write_text(game_overlay_created(overlay.pid), encoding="utf-8")
        args = (str(log), "-1", *TV, "0", str(os.getpid()))
        code, said = run(exe, "steam-menu-follow", *args)
        assert code == 0
        assert said == (
            f"left: Steam's menu is in overlay {overlay.pid} for pid {os.getpid()}, "
            "which has no window on the TV"
        )
    finally:
        overlay.kill()


@pytest.mark.parametrize(
    ("after", "want"),
    [
        ("", "could not focus Big Picture"),
        # Steam can write its menu as shown before Big Picture is uncovered: still behind the app.
        (BIG_PICTURE_MENU, "could not focus Big Picture"),
        # An overlay's menu closing is Steam's answer, and Big Picture has nothing to show.
        (MENU_IN_GAME_HIDDEN, "left: Steam showed no overlay within 2 s (a menu closing)"),
    ],
)
def test_follow_over_an_app_steam_does_not_draw_in(exe, tmp_path, after, want):
    log = tmp_path / "webhelper.txt"
    before = game_overlay_created(27936)
    log.write_text(before + after, encoding="utf-8")
    start = str(len(before.encode("utf-8")))
    # The app: the desktop, which no overlay draws over. Big Picture: no window at all, so the
    # helper says it could not focus it, and nothing moves on the PC the test runs on.
    app = str(ctypes.windll.user32.GetDesktopWindow())
    args = (str(log), start, *TV, "0", "0", app, "1")
    assert run(exe, "steam-menu-follow", *args) == (0, want)


def test_follow_leaves_a_game_whose_steam_ui_is_closed(exe, tmp_path):
    overlay = subprocess.Popen(  # noqa: S603 - this interpreter
        [sys.executable, "-c", "import time; time.sleep(60)", "-pid", str(os.getpid())]
    )
    try:
        log = tmp_path / "webhelper.txt"
        closed = f"[x] gamepadoverlay_uid{overlay.pid}-'SP Overlay': WasHidden 1: (0, 0) 1x1\n"
        log.write_text(game_overlay_created(overlay.pid) + closed, encoding="utf-8")
        args = (str(log), "-1", *TV, "0", str(os.getpid()))
        code, said = run(exe, "steam-menu-follow", *args)
        assert code == 0
        assert said.startswith("left: Steam showed no overlay"), said
    finally:
        overlay.kill()


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("-", "0", "1", "2", "3"),
        ("-", "0", "1", "2", "3", "4", "5", "x"),
        ("-", "0", "1", "2", "3", "4", "5", "6", "7"),
        ("-", "x", "1", "2", "3", "4"),
        ("-", "0", "1", "2", "3", "y"),
        ("-", "0", "1", "2", "3", "4", "z"),
    ],
)
def test_steam_menu_follow_usage(exe, args):
    assert run(exe, "steam-menu-follow", *args)[0] == USAGE
