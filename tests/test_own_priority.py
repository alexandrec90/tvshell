"""The helper runs above normal priority, whoever started it (``OwnPriority`` in helper/TvShell.cs).

devkit's scheduled jobs run at Task Scheduler priority 7, below normal, and a process
inherits its starter's priority class: every deploy started the helper below normal. With
the game, Kodi and Chrome busy, Windows then left it without CPU for seconds at a time, and
on 2026-12-10 every thread in it, the stall watchdog's own included, froze for 5 to 49 s
while the controller did nothing on the TV. The helper then raised itself to normal.

Normal was not enough. On 2026-12-12 at 16:39, with the game in front on the desk and the
PC driven over remote desktop, the helper at normal froze again: 11.7 s and 15 s, its
watchdog thread with it, 0.0 s of its CPU and 4 page faults across the second hold, and a
focus change reached it 13 s late. Few faults and no CPU is starvation, not the disk: the
foreground game's threads, boosted by Windows, outranked it. The helper uses almost no CPU,
so above normal costs the game nothing and lets it run when it has something to do.

``plan`` runs the decision. ``ensure`` is the fault itself: the exe is started below
normal, as devkit starts it, or at normal, as sign-in starts it, and must end above
normal. Both are ``ci_e2e`` (``tests/conftest.py``), since they need Windows.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci_e2e

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
COVERS = ("OwnPriority.Raise", "OwnPriority.Ensure", "OwnPriority.Cli", "mode:own-priority")

RAISE, LEAVE, BAD = 1, 0, 254
# Windows' process creation flags for a priority class (subprocess has the constants only on
# Windows, and mypy reads this module on any platform).
BELOW_NORMAL = 0x00004000
IDLE = 0x00000040
HIGH = 0x00000080


def own_priority(exe: Path, *args: str, creationflags: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "own-priority", *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        creationflags=creationflags,
    )


@pytest.mark.parametrize(
    ("current", "expected"),
    [
        # what devkit's scheduled deploy started the helper at
        ("BelowNormal", RAISE),
        ("Idle", RAISE),
        ("belownormal", RAISE),  # case-insensitive
        # regression: sign-in's own class, at which the game starved it on 2026-12-12
        ("Normal", RAISE),
        # already there, or set higher on purpose: left alone
        ("AboveNormal", LEAVE),
        ("High", LEAVE),
        ("RealTime", LEAVE),
    ],
)
def test_plan(exe, current, expected):
    assert own_priority(exe, "plan", current).returncode == expected


@pytest.mark.parametrize(
    "args", [[], ["plan"], ["plan", "Fast"], ["plan", "5"], ["plan", "Normal", "x"], ["raise"]]
)
def test_bad_arguments_are_an_error(exe, args):
    assert own_priority(exe, *args).returncode == BAD


@pytest.mark.parametrize("flags", [BELOW_NORMAL, IDLE])
def test_started_below_normal_it_raises_itself_above_normal(exe, flags):
    # Started the way devkit's scheduled job starts it.
    done = own_priority(exe, "ensure", creationflags=flags)
    assert done.returncode == 0, done.stdout
    assert done.stdout.strip() == "AboveNormal"


def test_started_at_normal_it_raises_itself_above_normal(exe):
    # The fault itself: started the way sign-in starts it, the class the game starved.
    done = own_priority(exe, "ensure")
    assert done.returncode == 0, done.stdout
    assert done.stdout.strip() == "AboveNormal"


def test_started_higher_it_is_left_alone(exe):
    done = own_priority(exe, "ensure", creationflags=HIGH)
    assert done.returncode == 0, done.stdout
    assert done.stdout.strip() == "High"
