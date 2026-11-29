"""A TV app the helper has just found takes focus only when nobody is using anything else.

On 2026-11-28 18:00:43 a freshly installed helper found the Kodi open since 17:35 and focused it
over the game being played online. On 2026-11-29 12:09 Kodi crashed behind the game being played,
was restarted, took focus by itself, and the helper confirmed it. The decision runs through
``new-tv-app <found at start> <back from game> <focus on desk> <game in front>``.
"""

from __future__ import annotations

import subprocess

import pytest

COVERS = ("NewTvApp.Plan", "NewTvApp.Cli", "mode:new-tv-app")

FOCUS, FOUND_AT_START, DESK, GAME, BACK_TO_GAME, USAGE = 1, 0, 2, 3, 4, 254


def new_tv_app(exe, *args: str) -> int:
    return subprocess.run([str(exe), "new-tv-app", *args], check=False, timeout=30).returncode  # noqa: S603 - our own build


def test_kodi_restarted_after_a_crash_mid_game_gives_focus_back_to_the_game(exe):
    # Regression (2026-11-29 12:09): the restarted Kodi had taken focus, so the game was neither
    # focused nor on top, and the helper focused Kodi.
    assert new_tv_app(exe, "0", "1", "0", "0") == BACK_TO_GAME


def test_kodi_open_before_the_helper_started_keeps_focus_where_it_is(exe):
    # Regression (2026-11-28 18:00:43): the helper restarted mid-game and focused Kodi.
    assert new_tv_app(exe, "1", "0", "0", "1") == FOUND_AT_START


def test_kodi_restarted_behind_the_game_stays_behind(exe):
    assert new_tv_app(exe, "0", "0", "0", "1") == GAME


def test_a_tv_app_started_from_its_tile_takes_focus(exe):
    assert new_tv_app(exe, "0", "0", "0", "0") == FOCUS


@pytest.mark.parametrize(
    ("args", "want"),
    [
        (("0", "0", "1", "0"), DESK),
        (("0", "0", "1", "1"), DESK),
        (("0", "1", "1", "0"), BACK_TO_GAME),
        (("0", "1", "0", "1"), BACK_TO_GAME),
        (("1", "1", "0", "0"), FOUND_AT_START),
        (("1", "0", "1", "0"), FOUND_AT_START),
        (("1", "0", "0", "0"), FOUND_AT_START),
    ],
)
def test_found_at_start_then_back_from_game_then_desk_then_game(exe, args, want):
    assert new_tv_app(exe, *args) == want


@pytest.mark.parametrize(
    "args",
    [(), ("0", "0", "0"), ("0", "0", "0", "0", "0"), ("2", "0", "0", "0"), ("x", "0", "0", "0")],
)
def test_new_tv_app_usage(exe, args):
    assert new_tv_app(exe, *args) == USAGE
