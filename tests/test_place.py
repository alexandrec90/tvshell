"""Moving a window never holds the helper's thread.

On 2026-12-07 the helper moved the game's window to the desk while the game was still
loading. ``SetWindowPos`` waited for the game's thread to answer, and the helper's thread
was stuck for 9 and 11 s, logged as an ERROR. ``N.Place`` now asks the window's own thread
to move (``SWP_ASYNCWINDOWPOS``). The exe's ``place-busy`` mode makes a window whose thread
sleeps for 3 s, places it, and reads where it landed once that thread answers.
"""

from __future__ import annotations

import subprocess

COVERS = ("N.Place", "N.PlaceBusyCli", "N.PlaceBusy", "mode:place-busy")

PASSED, WAITED, NEVER_LANDED, SENT_AGAIN = 0, 1, 2, 3


def test_place_returns_at_once_and_the_move_lands(exe):
    result = subprocess.run([str(exe), "place-busy"], check=False, timeout=60).returncode  # noqa: S603 - our own build
    assert result == PASSED, {
        WAITED: "Place waited for the busy window's thread (the 2026-12-07 stall)",
        NEVER_LANDED: "the move was asked but never landed",
        SENT_AGAIN: "the same move was sent again while the first had not landed",
    }.get(result, f"exit {result}")
