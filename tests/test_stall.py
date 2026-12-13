"""A stuck helper thread names what it was doing.

On 2026-12-10 at 20:50 the helper's thread was stuck 16 s and its ERROR said "the trace has
what it was doing", but the trace had nothing between its last line and the late focus
event. ``Stall`` now keeps the step each handler on that thread is in, and a watchdog
thread traces a step held past its limit, once, with the windows Windows reports hung. The
exe's ``stall-watch`` mode holds steps on its own thread against a 300 ms limit.

At 22:50 the same evening the trace named "the controller's input" held 3.1 s while the focus
event behind the ERROR came 44 s late, and said neither how long the step was held nor what
came after it. A step traced as held is now traced again when the thread moves on, with how
long it was held, the full garbage collections meanwhile and the step that followed (codes 7
to 9), and both lines carry the PC's free memory.

On 2026-12-11 at 16:37 a 58 s hold named no hung window, and whether the thread was running,
waiting on the disk for its own trimmed pages or given no CPU was a guess. The end line now
says the page faults and CPU time the helper had while the step was held (code 10).

On 2026-12-12 at 16:40 a 15 s hold had 0.0 s of CPU and 4 page faults, and starvation was
still read from those numbers. A held step is now traced with what Windows' scheduler has the
held thread doing: ready and given no CPU, waiting and on what (the disk, another process), or
running (codes 11 and 12).
"""

from __future__ import annotations

import subprocess

COVERS = (
    "Stall.Enter",
    "Stall.Leave",
    "Stall.Check",
    "Stall.Seconds",
    "Stall.Since",
    "Stall.Memory",
    "Stall.Hung",
    "Stall.Start",
    "Stall.Cli",
    "Stall.Moved",
    "Stall.TakeMoved",
    "Stall.PageFaults",
    "Stall.CpuMs",
    "Stall.Scheduling",
    "Stall.HeldThread",
    "mode:stall-watch",
)

MESSAGES = {
    1: "a step just entered was reported as stuck",
    2: "a step held past the limit was not reported",
    3: "a held step was reported twice",
    4: "a step already left was reported",
    5: "the step a nested one returned to was not reported",
    6: "the watchdog thread did not report a held step with the hung windows and free memory",
    7: "a held step's end was not reported with how long it was held and what came next",
    8: "an end was reported for a step never reported held, twice, or while still in it",
    9: "the watchdog thread did not report a held step's end with the free memory",
    10: "a held step's end did not say the page faults and CPU time the helper had meanwhile",
    11: "a held step was reported without what Windows had the held thread doing",
    12: "a starved, paging or running thread was named wrongly",
}


def test_a_held_step_is_reported_once(exe):
    result = subprocess.run([str(exe), "stall-watch"], check=False, timeout=60).returncode  # noqa: S603 - our own build
    assert result == 0, MESSAGES.get(result, f"exit {result}")
