"""After Home, the app Steam opened its menu in gets focus (``SteamMenu``).

Where Steam opens its menu cannot be predicted. On 2026-11-28 20:51 it opened in the game behind
a Kodi in front; on 2026-11-29 11:31, after Live TV had been chosen in that menu, it opened in
Kodi, and the helper, sure it was the game, focused the game: the menu showed and nothing reached
it. So the helper reads the overlay Steam's ``webhelper.txt`` says it showed and focuses the app
that overlay serves. Tested through ``steam-overlay-shown <file>``,
``steam-overlay-target <command line>`` and ``steam-menu-follow <log> <from> <x> <y> <w> <h>``.
"""

from __future__ import annotations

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


@pytest.mark.parametrize(
    "args",
    [(), ("-", "0", "1", "2", "3"), ("-", "x", "1", "2", "3", "4"), ("-", "0", "1", "2", "3", "y")],
)
def test_steam_menu_follow_usage(exe, args):
    assert run(exe, "steam-menu-follow", *args)[0] == USAGE
