"""What the helper counts as the desk (``DeskArea`` in helper/TvShell.cs): every display but the TV.

Regression: the desk was the primary display alone. A second desk monitor, added beside it,
lay outside the mouse's confinement, and a window focused there counted as neither desk nor
TV, so a controller press left it alone. The cases run through the exe's ``desk-area`` mode:
``clip`` prints the rectangle the mouse is confined to, ``on`` exits 1 for a point on the desk.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

BAD = 254

# This PC's layout once the second desk monitor came: the TV left of it, the primary desk at 0,0.
DESK = "0,0,1920,1200*"
TV_FAR_LEFT = "-2944,0,1024,768"
DESK2 = "-1920,0,1920,1200"
# The two-display layout before it: the TV right of the desk.
TV_RIGHT = "1920,0,1280,768"

pytestmark = pytest.mark.ci_e2e

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
COVERS = (
    "DeskArea.Of",
    "DeskArea.Clip",
    "DeskArea.Contains",
    "DeskArea.Live",
    "DeskArea.Screens",
    "DeskArea.Bounds",
    "DeskArea.Holds",
    "DeskArea.Cli",
    "mode:desk-area",
)


def run(exe: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "desk-area", *args], capture_output=True, text=True, check=False, timeout=30
    )


def clip(exe: Path, tv: str, *displays: str) -> str:
    done = run(exe, "clip", tv, *displays)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout.strip()


@pytest.mark.parametrize(
    ("tv", "displays", "expected"),
    [
        # both desk monitors, the TV beyond the second: the mouse moves across both
        ("1", [DESK, TV_FAR_LEFT, DESK2], "-1920,0,3840,1200"),
        ("2", [DESK2, DESK, TV_FAR_LEFT], "-1920,0,3840,1200"),  # in any order
        # one desk monitor: the primary display, as before
        ("1", [DESK, TV_RIGHT], "0,0,1920,1200"),
        # no TV found: only the primary is the desk, a display nobody identified may be the TV
        ("-", [DESK, TV_FAR_LEFT, DESK2], "0,0,1920,1200"),
        ("-", [DESK], "0,0,1920,1200"),
        # the TV between the two desk monitors: one rectangle around both would take it in
        ("1", [DESK, TV_RIGHT, "3200,0,1920,1200"], "0,0,1920,1200"),
        # ...and if the TV is the primary as well, there is no desk rectangle at all
        ("0", ["1920,0,1280,768*", "0,0,1920,1200", "3200,0,1920,1200"], "0,0,0,0"),
        # the TV made primary, the desk monitors beside each other: they are the desk
        ("0", ["0,0,1280,768*", "1280,0,1920,1200", "3200,0,1920,1200"], "1280,0,3840,1200"),
    ],
)
def test_clip(exe, tv, displays, expected):
    assert clip(exe, tv, *displays) == expected


@pytest.mark.parametrize(
    ("point", "tv", "displays", "on"),
    [
        ("100,100", "1", [DESK, TV_FAR_LEFT, DESK2], 1),  # the primary desk monitor
        ("-1000,600", "1", [DESK, TV_FAR_LEFT, DESK2], 1),  # the second desk monitor
        ("-2500,300", "1", [DESK, TV_FAR_LEFT, DESK2], 0),  # the TV
        ("-1000,1300", "1", [DESK, TV_FAR_LEFT, DESK2], 0),  # below every display
        ("-1000,600", "-", [DESK, TV_FAR_LEFT, DESK2], 0),  # no TV found: primary only
        ("2000,100", "1", [DESK, TV_RIGHT], 0),
    ],
)
def test_on(exe, point, tv, displays, on):
    assert run(exe, "on", point, tv, *displays).returncode == on


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("clip",),
        ("clip", "1"),
        ("clip", "x", DESK),
        ("clip", "1", DESK),  # the TV's index is past the list
        ("clip", "-2", DESK),
        ("clip", "-", "0,0,1920"),
        ("clip", "-", "a,0,1920,1200*"),
        ("on", "1,1", "-"),
        ("on", "1", "-", DESK),
        ("nope", "-", DESK),
    ],
)
def test_bad_arguments(exe, args):
    assert run(exe, *args).returncode == BAD


READ = re.compile(r"clip (-?\d+),(-?\d+),(\d+),(\d+) desk (\d+) tv (\S+)")


def test_read_reports_the_live_desk(exe):
    # Read-only: this PC's displays (a CI runner has one, the primary, and no tv.cfg).
    done = run(exe, "read")
    assert done.returncode == 0, done.stdout + done.stderr
    found = READ.fullmatch(done.stdout.strip())
    assert found, done.stdout
    assert int(found.group(3)) > 0 and int(found.group(4)) > 0
    assert int(found.group(5)) >= 1
    assert found.group(6) == "-"  # the exe fixture has no tv.cfg beside it


def test_read_loads_the_tv_cfg_beside_the_exe(exe, tmp_path):
    # Regression: the command modes return before Main loads tv.cfg, so `read` never knew the
    # TV and reported only the primary display as the desk on a PC with two desk monitors.
    here = tmp_path / exe.name
    shutil.copy2(exe, here)
    (tmp_path / "tv.cfg").write_text("monitor=TVX1234,OTH9999\n", encoding="utf-8")
    done = run(here, "read")
    found = READ.fullmatch(done.stdout.strip())
    assert found, done.stdout + done.stderr
    assert found.group(6) == "TVX1234,OTH9999"
