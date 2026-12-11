"""Keeping a TV app on the TV never waits on a window that does not answer.

On 2026-12-10 at 20:50 Kodi was loading its programme guide with its window unanswered,
the desk took focus, and the helper's thread was stuck 16 s, logged as an ERROR ("the
helper's thread was stuck: a focus change reached it 16 s late"), every press and focus
change behind it. Raising Kodi over the TV and fitting it borderless are synchronous
``SetWindowPos`` and ``SetWindowLong`` calls, which return only once Kodi's thread has
handled them. ``N.Raise`` and ``N.FitBorderless`` now ask first and do nothing for a busy
window. The exe's ``window-busy`` mode makes a window whose thread sleeps for 3 s, calls
both while it is busy and ``FitBorderless`` again once it answers.
"""

from __future__ import annotations

import subprocess

COVERS = ("N.Raise", "N.FitBorderless", "N.WindowBusyCli", "mode:window-busy")

PASSED, RAISE_WAITED, FIT_WAITED, NOT_FITTED = 0, 1, 2, 3


def test_a_busy_tv_app_window_is_never_waited_on(exe):
    result = subprocess.run([str(exe), "window-busy"], check=False, timeout=60).returncode  # noqa: S603 - our own build
    assert result == PASSED, {
        RAISE_WAITED: "raising a busy window waited for its thread (the 2026-12-10 stall)",
        FIT_WAITED: "fitting a busy window borderless waited for its thread",
        NOT_FITTED: "a window that answers was not fitted borderless to the rectangle",
    }.get(result, f"exit {result}")
