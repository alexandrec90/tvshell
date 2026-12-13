"""Windows cannot trim the helper's pages (``WorkingSetFloor`` in helper/TvShell.cs).

On 2026-12-11 at 16:37, with the game loading, the PC's free memory fell from 2.9 GB to
1.3 GB and Windows trimmed the helper from 29 MB to 17 MB. Its thread and the stall
watchdog's then froze for up to 58 s in whatever step each was in, a focus change reached
the helper 118 s late, and the controller did nothing on the TV. It already ran at normal
priority with every method compiled, so what was left was the disk, for every trimmed page
touched again. The helper now holds a hard minimum working set above all it uses.

``held`` runs the decision. ``ensure`` is the fault's cause itself: the exe asks Windows for
the floor and reads it back from Windows, so a floor Windows refuses or ignores fails here.
Both are ``ci_e2e`` (``tests/conftest.py``), since they need Windows.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci_e2e

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
COVERS = (
    "WorkingSetFloor.Held",
    "WorkingSetFloor.Ensure",
    "WorkingSetFloor.Cli",
    "mode:working-set-floor",
)

HELD, NOT_HELD, BAD = 1, 0, 254
MB = 1024 * 1024
HARD_MIN, HARD_MAX_DISABLE, SOFT_MIN = 0x1, 0x8, 0x2


def floor(exe: Path, *args: str) -> int:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "working-set-floor", *args], check=False, timeout=60
    ).returncode


@pytest.mark.parametrize(
    ("min_bytes", "flags", "expected"),
    [
        (96 * MB, HARD_MIN | HARD_MAX_DISABLE, HELD),
        (128 * MB, HARD_MIN, HELD),
        # regression: Windows' default, a soft minimum it trims below under pressure
        (200 * 1024, SOFT_MIN | HARD_MAX_DISABLE, NOT_HELD),
        (96 * MB, SOFT_MIN, NOT_HELD),
        (0, 0, NOT_HELD),
        # hard, but too low to keep what the helper holds
        (16 * MB, HARD_MIN, NOT_HELD),
    ],
)
def test_held(exe, min_bytes, flags, expected):
    assert floor(exe, "held", str(min_bytes), str(flags)) == expected


@pytest.mark.parametrize(
    "args", [[], ["held"], ["held", "x", "1"], ["held", "1"], ["held", "1", "1", "1"], ["set"]]
)
def test_bad_arguments_are_an_error(exe, args):
    assert floor(exe, *args) == BAD


def test_windows_holds_the_floor(exe):
    assert floor(exe, "ensure") == 0
