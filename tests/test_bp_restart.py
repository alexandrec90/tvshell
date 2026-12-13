"""Big Picture's restart after the game goes (``BpRestart``): once per quit, never stale.

Run through the exe's ``bp-restart`` mode: each argument is ``<seconds>:<event>``, played in
order as the tray helper plays them, and the mode prints what it sent Steam.
"""

from __future__ import annotations

import subprocess

import pytest

pytestmark = pytest.mark.ci_e2e

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
COVERS = (
    "BpRestart.Schedule",
    "BpRestart.Drop",
    "BpRestart.Due",
    "BpRestart.Cli",
    "mode:bp-restart",
)

BAD_ARGUMENTS = 254


def run(exe, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "bp-restart", *args], check=False, timeout=30, capture_output=True, text=True
    )


def quit_at(at: int, until: int) -> list[str]:
    """The game quitting at `at`, and the helper's tick each second up to `until`."""
    return [f"{at}:gone", *(f"{t}:tick" for t in range(at + 1, until + 1))]


def actions(exe, *args: str) -> list[str]:
    done = run(exe, *args)
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


def test_a_quit_closes_big_picture_then_opens_it(exe):
    assert actions(exe, *quit_at(0, 20)) == ["3:close", "7:open"]


def test_a_game_started_again_before_the_open_leaves_nothing_pending(exe):
    # 2026-12-12 20:19-20:21: quit, close sent, game started again at 6 s, before the open
    # at 7. The open stayed pending and fired the moment the game next exited, ahead of
    # that exit's own close and open: Big Picture opened, closed and opened again.
    events = [*quit_at(0, 5), "6:started", *quit_at(120, 140)]
    assert actions(exe, *events) == ["3:close", "123:close", "127:open"]


def test_a_game_started_again_before_the_close_sends_nothing(exe):
    events = [*quit_at(0, 2), "2:started", *quit_at(60, 80)]
    assert actions(exe, *events) == ["63:close", "67:open"]


def test_a_second_quit_reschedules_from_its_own_time(exe):
    events = [*quit_at(0, 1), *quit_at(2, 20)]
    assert actions(exe, *events) == ["5:close", "9:open"]


def test_nothing_due_without_a_quit(exe):
    assert actions(exe, "1:tick", "2:started", "3:tick") == []


@pytest.mark.parametrize("bad", ["nonsense", "1:explode", "x:tick", "1:2:tick"])
def test_bad_arguments(exe, bad):
    assert run(exe, "0:gone", bad).returncode == BAD_ARGUMENTS
