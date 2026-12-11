"""A stuck helper thread names what it was doing.

On 2026-12-10 at 20:50 the helper's thread was stuck 16 s and its ERROR said "the trace has
what it was doing", but the trace had nothing between its last line and the late focus
event. ``Stall`` now keeps the step each handler on that thread is in, and a watchdog
thread traces a step held past its limit, once, with the windows Windows reports hung. The
exe's ``stall-watch`` mode holds steps on its own thread against a 300 ms limit.

The first watched stall (22:50 the same day) was reported at 3.1 s and said nothing more:
how long it lasted came only from the late focus event. The watchdog now also traces the
step's end, with how long it lasted, and both lines carry the PC's free memory.
"""

from __future__ import annotations

import subprocess

COVERS = (
    "Stall.Enter",
    "Stall.Leave",
    "Stall.Check",
    "Stall.Over",
    "Stall.Seconds",
    "Stall.Memory",
    "Stall.Hung",
    "Stall.Start",
    "Stall.Cli",
    "mode:stall-watch",
)

MESSAGES = {
    1: "a step just entered was reported as stuck",
    2: "a step held past the limit was not reported",
    3: "a held step was reported twice",
    4: "a step already left was reported",
    5: "the step a nested one returned to was not reported",
    6: "the watchdog thread did not report a held step with the hung windows and free memory",
    7: "the watchdog thread did not trace the end of a reported step, with how long and the memory",
    8: "the end of a step was traced while the thread was still in it",
}


def test_a_held_step_is_reported_once(exe):
    result = subprocess.run([str(exe), "stall-watch"], check=False, timeout=60).returncode  # noqa: S603 - our own build
    assert result == 0, MESSAGES.get(result, f"exit {result}")
