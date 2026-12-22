"""A game Steam installed plays on the TV (``SteamGame`` in helper/TvShell.cs).

Regression (2026-12-21): a Steam game started from Big Picture on the TV opened on the primary
desk monitor and stayed there, because the helper moved only the game named in ``game.cfg``.
The cases run through the exe's ``steam-game`` mode.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci_e2e

COVERS = (
    "Game.Playing",
    "SteamGame.Takes",
    "SteamGame.StartScreen",
    "SteamGame.Running",
    "SteamGame.Is",
    "SteamGame.PathOf",
    "SteamGame.Exclusive",
    "SteamGame.Cli",
    "mode:steam-game",
)

GAME = r"D:\Library\steamapps\common\Some Game\thegame.exe"
NOT_FOUND, FOUND, BAD = 0, 1, 254


def steam_game(exe: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "steam-game", *args], check=False, capture_output=True, text=True, timeout=60
    )


@pytest.mark.parametrize(
    ("path", "titled", "window", "tv", "expected"),
    [
        (GAME, "0", ("1920", "1200"), ("1280", "768"), 1),
        (GAME, "0", ("1280", "768"), ("1280", "768"), 1),
        # its launcher: small, or with a title bar
        (GAME, "0", ("835", "400"), ("1280", "768"), 0),
        (GAME, "1", ("1920", "1200"), ("1280", "768"), 0),
        # Steam itself, and anything else
        (r"C:\Steam\bin\steamwebhelper.exe", "0", ("1920", "1200"), ("1280", "768"), 0),
        ("", "0", ("1920", "1200"), ("1280", "768"), 0),
        # no TV
        (GAME, "0", ("1920", "1200"), ("0", "0"), 0),
    ],
)
def test_which_window_is_a_steam_game(exe, path, titled, window, tv, expected) -> None:
    assert steam_game(exe, "takes", path, titled, *window, *tv).returncode == expected


@pytest.mark.parametrize(
    ("steam", "said", "screen"),
    [
        ("1", "-", "tv"),
        ("1", "desk", "tv"),  # what the configured game's launcher wrote is not about this one
        ("0", "-", "desk"),
        ("0", "tv", "tv"),
        ("0", "desk", "desk"),
    ],
)
def test_the_screen_a_session_starts_on(exe, steam, said, screen) -> None:
    result = steam_game(exe, "start", steam, said)
    assert (result.returncode, result.stdout.strip()) == (0, screen)


def test_a_running_steam_game_is_found_until_it_exits(exe, tmp_path) -> None:
    folder = tmp_path / "steamapps" / "common" / "Some Game"
    folder.mkdir(parents=True)
    installed = Path(shutil.copy2(exe, folder / "thegame.exe"))
    assert steam_game(installed, "live", "0").returncode == FOUND
    assert steam_game(installed, "live", "1").returncode == NOT_FOUND  # a titled window
    assert steam_game(exe, "live", "0").returncode == NOT_FOUND  # outside a Steam library


def test_bad_arguments(exe) -> None:
    assert steam_game(exe, "live").returncode == BAD
    assert steam_game(exe, "takes", GAME, "0", "x", "1", "1", "1").returncode == BAD
