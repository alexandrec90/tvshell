"""Every method of the helper is compiled at start, off the helper's thread.

On 2026-12-10 at 22:50 the first controller report in the helper's 80 minutes held its
thread 49 s between the raw input read and the first line of ``OnPadReport``, a method
that had never run in that process, while the watchdog thread answered and no window was
hung. .NET compiles a method on first run, on the thread that runs it. ``Warm`` compiles
them all at start on a thread of its own; the exe's ``warm`` mode runs it and checks that
the controller's path was among them.
"""

from __future__ import annotations

import subprocess

COVERS = ("Warm.Run", "Warm.Start", "Warm.Cli", "mode:warm")

MESSAGES = {
    1: "the controller's path (Helper.OnPadReport, Helper.WndProc, PadNames.Of) was not compiled",
    2: "no method was compiled",
}


def test_the_controller_path_is_compiled_ahead(exe):
    result = subprocess.run([str(exe), "warm"], check=False, timeout=120).returncode  # noqa: S603 - our own build
    assert result == 0, MESSAGES.get(result, f"exit {result}")
