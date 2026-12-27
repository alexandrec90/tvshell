"""Giving focus never waits on a window that does not answer.

On 2026-12-08 and 12-09 a controller press while the game was changing screens handed focus
from the game to Kodi. ``N.Focus`` attached the helper's input to the game's thread first,
and the switch then waited for that thread, which answered nothing for about 10 s: the helper's
thread was stuck 8 and 11 s, logged as an ERROR, every press and focus change behind it.
``N.AttachTarget`` now attaches only to a thread whose window answers within 250 ms. The exe's
``focus-attach-busy`` mode makes a window whose thread answers nothing until it has been asked
once, then asks until it answers; no focus moves.

It used to ask the answering window once, at a set time, and a stalled CI runner missed that one
250 ms ask (2026-12-27). ``late`` is that runner: the window answers only 1.5 s after it is freed.
"""

from __future__ import annotations

import subprocess

import pytest

COVERS = (
    "N.AttachTarget",
    "N.Answers",
    "N.AttachBusyCli",
    "N.AttachBusy",
    "N.StayBusy",
    "N.WaitedEveryTime",
    "mode:focus-attach-busy",
)

PASSED, ATTACHED_BUSY, WAITED, NOT_ATTACHED = 0, 1, 2, 3


@pytest.mark.parametrize("late", [0, 1500])
def test_focus_does_not_attach_to_a_busy_window(exe, late):
    command = [str(exe), "focus-attach-busy", str(late)]
    result = subprocess.run(command, check=False, timeout=60).returncode  # noqa: S603 - our own build
    assert result == PASSED, {
        ATTACHED_BUSY: "Focus would attach to the busy window's thread (the 2026-12-09 stall)",
        WAITED: "deciding whether to attach waited for the busy thread",
        NOT_ATTACHED: "an answering window's thread was not attached to",
    }.get(result, f"exit {result}")
