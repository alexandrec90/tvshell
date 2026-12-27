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

On 2026-12-12 at 16:40 a focus change came 13 s late: the tick held 15.6 s with 4 page faults
and no CPU, and the watchdog's own thread went 11.8 s without a line, so no thread of the
helper ran at all. Whether the PC's processors were busy (starvation) or idle (something
outside held the helper, or the PC paused) the trace did not say. The end line now says how
long the watchdog went unrun and how busy the processors were, with the verdict
(``stall-verdict``, code 11 of ``stall-watch``), and the ERROR carries the verdict.
"""

from __future__ import annotations

import re
import subprocess

import pytest

COVERS = (
    "Stall.Verdict",
    "Stall.LateLine",
    "Stall.VerdictCli",
    "Stall.WatchGapMs",
    "Stall.BusyTicks",
    "Stall.Recent",
    "mode:stall-verdict",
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
    11: "a held step's end did not say how long the watchdog went unrun, how busy the PC was, and why",
}


def test_a_held_step_is_reported_once(exe):
    result = subprocess.run([str(exe), "stall-watch"], check=False, timeout=60).returncode  # noqa: S603 - our own build
    assert result == 0, MESSAGES.get(result, f"exit {result}")


PAGING, STARVED, FROZEN, BUSY, BLOCKED, BAD = 1, 2, 3, 4, 5, 254


def verdict(exe, *args: int | str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "stall-verdict", *map(str, args)],
        check=False,
        timeout=60,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    # held ms, page faults, CPU ms, watchdog unrun ms, PC processors busy %, verdict
    ("case", "expected"),
    [
        # regression, 2026-12-12 16:40: the tick held 15.6 s with 4 page faults and no CPU, the
        # watchdog itself silent for 11.8 s, and the ERROR could only say "stuck"
        ((15600, 4, 0, 11800, 30), FROZEN),
        ((15600, 4, 0, 11800, 97), STARVED),
        # 2026-12-11 16:37: trimmed pages read back from the disk
        ((11700, 1197, 0, 300, 40), PAGING),
        ((4000, 20, 3500, 250, 50), BUSY),
        # the watchdog kept running while the helper's thread waited in a call
        ((3300, 51, 0, 250, 20), BLOCKED),
    ],
)
def test_a_stall_says_why_the_helper_was_stuck(exe, case, expected):
    done = verdict(exe, 13359, *case)
    assert done.returncode == expected, done.stdout
    line = done.stdout.strip()
    # the ERROR a late focus change logs carries the verdict, with no number but the lateness,
    # so each kind of stall is a health finding of its own and recurrences of one are one
    head = "the helper's thread was stuck: a focus change reached it 13 s late"
    assert line.startswith(head + ", "), line
    assert not re.search(r"\d", line.removeprefix(head)), line


def test_a_late_focus_change_with_no_stall_traced_says_so(exe):
    done = verdict(exe, 13359)
    assert done.returncode == 0, done.stdout
    assert "no stall was traced" in done.stdout


def test_a_stall_verdict_refuses_bad_arguments(exe):
    assert verdict(exe, 1, 2, 3).returncode == BAD
    assert verdict(exe, 1, "a", 2, 3, 4, 5).returncode == BAD
