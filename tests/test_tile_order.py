"""A TV app's tile started while the game's tile runs says so on the TV (``TileOrder``).

Steam's on-screen keyboard in the game works only while the game's tile is the most recently
started one still running. On 2026-11-28, with Live TV's tile started after the game, every press
of the keyboard button after the first opened the keyboard and closed it again; restarting the
game with Kodi open fixed it. The decision runs through
``tile-order <game running> <store launcher running> <tile stays>``, and the notice through
``tile-order-notice <tile stays>`` against a ``game.cfg`` beside the build naming this very
interpreter as the game, so it is running.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

COVERS = (
    "TileOrder.Breaks",
    "TileOrder.Notice",
    "TileOrder.Cli",
    "TileOrder.NoticeCli",
    "mode:tile-order",
    "mode:tile-order-notice",
)

BREAKS, FINE, USAGE = 1, 0, 254


def run(exe, *args: str) -> int:
    return subprocess.run([str(exe), *args], check=False, timeout=60).returncode  # noqa: S603 - our own build


def test_live_tv_started_over_the_running_game_warns(exe):
    # Regression (2026-11-28): Live TV's tile started after the game broke the game's keyboard.
    assert run(exe, "tile-order", "1", "0", "1") == BREAKS


@pytest.mark.parametrize(
    ("args", "want", "why"),
    [
        (("0", "1", "1"), BREAKS, "the store launcher is the start of the game's tile"),
        (("1", "1", "1"), BREAKS, "game and store launcher"),
        (("0", "0", "1"), FINE, "no game: nothing to break"),
        (("1", "0", "0"), FINE, "a tile that only switches an open Kodi's section ends at once"),
        (("0", "0", "0"), FINE, "nothing at all"),
    ],
)
def test_breaks_only_when_a_tile_that_stays_starts_behind_the_game(exe, args, want, why):
    assert run(exe, "tile-order", *args) == want, why


@pytest.mark.parametrize(
    "args", [(), ("1", "1"), ("1", "1", "1", "1"), ("2", "0", "1"), ("x", "0", "1")]
)
def test_tile_order_usage(exe, args):
    assert run(exe, "tile-order", *args) == USAGE


@pytest.fixture
def game_cfg(exe):
    """Writes the ``game.cfg`` beside the build for one test, and removes it after."""
    path = Path(exe).parent / "game.cfg"

    def write(text: str) -> None:
        path.write_text(text, encoding="utf-8")

    yield write
    path.unlink(missing_ok=True)


def test_notice_warns_while_the_game_runs(exe, game_cfg):
    game_cfg(f"process={Path(sys.executable).stem}\n")
    assert run(exe, "tile-order-notice", "1") == BREAKS


def test_notice_is_quiet_for_a_tile_that_ends_at_once(exe, game_cfg):
    game_cfg(f"process={Path(sys.executable).stem}\n")
    assert run(exe, "tile-order-notice", "0") == FINE


def test_notice_is_quiet_without_the_game(exe, game_cfg):
    game_cfg("process=NoSuchGame\nlauncher=x.exe\nlauncher_process=NoSuchStoreLauncher\n")
    assert run(exe, "tile-order-notice", "1") == FINE


@pytest.mark.parametrize("args", [(), ("2",), ("1", "1")])
def test_tile_order_notice_usage(exe, args):
    assert run(exe, "tile-order-notice", *args) == USAGE
