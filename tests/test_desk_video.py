"""A video on the desk, seen by its picture (``DeskVideo`` in helper/TvShell.cs).

Regression (2026-12-14): media on the desk was found by its sound alone, so the desk could go
dark under a muted video, and in the silence between two videos. The decisions run through
the exe's ``desk-video`` mode; the picture reader is run on a window that really moves.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci_e2e

COVERS = (
    "DeskVideo.Steady",
    "DeskVideo.Hears",
    "DeskVideo.Holds",
    "DeskVideo.LookDue",
    "DeskVideo.KeepsOn",
    "DeskVideo.Sample",
    "DeskVideo.Grab",
    "DeskVideo.Look",
    "DeskVideo.Num",
    "DeskVideo.Cli",
    "DeskVideo.Since",
    "DeskVideo.Tick",
    "DeskVideo.Begin",
    "DeskVideo.HoldDisplays",
    "DeskVideo.Record",
    "mode:desk-video",
)
BAD = 254
TIMEOUT = 600
LONG_AGO = 1e9


def run(exe: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "desk-video", *args], capture_output=True, text=True, check=False, timeout=60
    )


@pytest.mark.parametrize(
    ("cells", "steady"),
    [
        # one column per cell, one row per frame: four steps
        ([(10, 10), (20, 10), (10, 10), (20, 10), (10, 10)], "0"),  # moves every step
        (
            [(10, 10), (20, 11), (10, 10), (20, 11), (20, 10)],
            "0",
        ),  # three of four; 1 level is noise
        ([(10, 10), (20, 10), (20, 10), (20, 10), (10, 10)], "-"),  # a caret: two of four
        ([(10, 10), (20, 20)], "-"),  # too few frames to say
        ([(10, 10), (20,), (10, 10)], "-"),  # a frame that could not be read
    ],
)
def test_steady(exe, cells, steady):
    done = run(exe, "steady", *("".join(f"{c:02x}" for c in frame) for frame in cells))
    assert (done.returncode, done.stdout.strip()) == (0, f"steady={steady}")


@pytest.mark.parametrize(
    ("idle", "timeout", "lit", "since_seen", "since_look", "due"),
    [
        (TIMEOUT - 120, TIMEOUT, 1, LONG_AGO, LONG_AGO, 1),  # known before Windows' timeout
        (TIMEOUT - 121, TIMEOUT, 1, LONG_AGO, LONG_AGO, 0),  # someone may be at the desk
        (5000, TIMEOUT, 1, 5, 9, 0),  # one look every ten seconds
        (5000, 0, 1, 5, LONG_AGO, 0),  # the monitors never time out
        (5000, TIMEOUT, 0, 60, LONG_AGO, 1),  # went dark under a video: that has to be seen
        (5000, TIMEOUT, 0, 301, LONG_AGO, 0),  # dark with nothing playing
    ],
)
def test_look_due(exe, idle, timeout, lit, since_seen, since_look, due):
    args = (str(v) for v in (idle, timeout, lit, since_seen, since_look))
    assert run(exe, "due", *args).returncode == due


@pytest.mark.parametrize(
    ("since_media", "since_release", "keeps"),
    [
        (0, LONG_AGO, 1),
        (179, LONG_AGO, 1),  # the gap between two videos, a still scene
        (180, LONG_AGO, 0),
        (180, 1, 1),  # Windows may be switching the displays off: no DDC/CI on top of that
        (210, 30, 0),
    ],
)
def test_keeps_on(exe, since_media, since_release, keeps):
    assert run(exe, "keeps", str(since_media), str(since_release)).returncode == keeps


@pytest.mark.parametrize(
    ("idle", "timeout", "lit", "since_media", "hears"),
    [
        (TIMEOUT - 120, TIMEOUT, 1, LONG_AGO, 1),
        (TIMEOUT - 121, TIMEOUT, 1, LONG_AGO, 0),  # someone may be at the desk
        (5000, 0, 1, 0, 0),  # the monitors never time out
        (5000, TIMEOUT, 0, 5, 1),  # went dark under media that plays on
        (5000, TIMEOUT, 0, 180, 0),  # dark with nothing playing: a ping is not media gone dark
    ],
)
def test_hears(exe, idle, timeout, lit, since_media, hears):
    args = (str(v) for v in (idle, timeout, lit, since_media))
    assert run(exe, "hears", *args).returncode == hears


@pytest.mark.parametrize(
    ("idle", "display_on", "blanked", "held", "since_media", "holds"),
    [
        (TIMEOUT - 120, 1, 0, 0, 0, 1),  # before Windows' timeout
        (TIMEOUT - 121, 1, 0, 1, 0, 0),  # someone may be at the desk
        (5000, 1, 0, 1, 179, 1),  # the gap between two videos
        (5000, 1, 0, 1, 180, 0),
        (5000, 0, 0, 0, 0, 0),  # already off: never taken then
        (5000, 0, 0, 1, 0, 1),
        (5000, 1, 1, 1, 0, 0),  # under the helper's own standby
    ],
)
def test_holds(exe, idle, display_on, blanked, held, since_media, holds):
    args = (str(v) for v in (idle, TIMEOUT, display_on, blanked, held, since_media))
    assert run(exe, "holds", *args).returncode == holds


def test_media_only_heard_holds_the_desk_and_its_dark_minutes_are_logged(exe, tmp_path):
    """Regression (2026-12-15): Chrome played ten minutes on an idle desk with a picture that
    hardly moved. The helper held nothing, and had the desk gone dark it would have logged
    nothing. The display goes "off" after 4 s here; the next look, 10 s on, must record it."""
    ticked = run(exe, "tick", str(tmp_path), "1,1,1,1", "700", "600", "16", "chrome", "4")
    assert ticked.stdout.strip() == "keeps=chrome holding=1", ticked.stdout + ticked.stderr
    recorded = (tmp_path / "desk-video.log").read_text(encoding="utf-8").splitlines()
    said = [re.search(r"display=(\w+) .* app=(\S+) .*sound=1 game=0 held=1$", r) for r in recorded]
    assert [m and m.groups() for m in said] == [("on", "chrome"), ("off", "chrome")], recorded


def test_the_acceptance_check_reads_the_line_the_helper_writes(exe):
    script = Path(__file__).resolve().parent.parent / "checks" / "desk_media.py"
    spec = importlib.util.spec_from_file_location("desk_media_line", script)
    assert spec is not None and spec.loader is not None
    check = importlib.util.module_from_spec(spec)
    sys.modules["desk_media_line"] = check
    spec.loader.exec_module(check)
    done = run(exe, "sample", "4", "1", "700.4", "600", "some player", "1", "0", "0", "1")
    assert done.returncode == 0
    (minute,) = check.minutes([f"2026-12-14 23:00:00 {done.stdout}"])
    assert (minute.power, minute.lit, minute.idle, minute.timeout) == (4, True, 700, 600)
    assert (minute.app, minute.video, minute.sound, minute.game) == (
        "some_player",
        True,
        False,
        False,
    )
    assert minute.dark
    assert minute.held is True


# A window that repaints every 50 ms, or never: a muted video, and a still page. A near-black
# speck in the corner, never focused: every deploy runs this while someone may be at the PC, and
# at 48x36 in light greys the owner saw a blinking square over their game and asked what it was.
# Seven shades, each a DeskVideo.Delta from the rest: the cycle (330 to 440 ms, as Windows' timer
# allows) outlasts the helper's gap between frames (220 ms and the read). Three shades came round
# in 150 to 190 ms, so frames could keep landing on one shade and the moving window read as still.
WINDOW = """
import sys, tkinter
root = tkinter.Tk()
root.overrideredirect(True)
root.attributes("-topmost", True)
root.geometry("6x5+0+0")
colours = ["#" + f"{grey:02x}" * 3 for grey in range(0, 14, 2)]
def paint(n=0):
    root.configure(bg=colours[n % len(colours)])
    if sys.argv[1] == "moving":
        root.after(50, paint, n + 1)
paint()
root.update()
print("up", flush=True)
root.after(30000, root.destroy)
root.mainloop()
"""


@pytest.mark.parametrize("picture", ["moving", "still"])
def test_a_silent_moving_picture_is_a_video_and_a_still_one_is_not(exe, picture, tmp_path):
    with subprocess.Popen(  # noqa: S603 - this interpreter, the script above
        [sys.executable, "-c", WINDOW, picture], stdout=subprocess.PIPE, text=True
    ) as shown:
        try:
            assert shown.stdout is not None
            assert shown.stdout.readline().strip() == "up", "the test window did not open"
            time.sleep(0.5)
            done = run(exe, "area", "1,1,4,3")
            # the helper's own tick, as if the desk had been idle past the timeout
            # and nothing on this PC were playing sound
            ticked = run(exe, "tick", str(tmp_path), "1,1,4,3", "700", "600", "8", "-", "8")
        finally:
            shown.kill()
    moving = picture == "moving"
    assert done.returncode == 0, done.stdout + done.stderr
    found = re.fullmatch(r"app=(\S+) cells=(\d+) game=0", done.stdout.strip())
    assert found, done.stdout
    assert (found.group(1) != "-") == moving, done.stdout
    said = re.fullmatch(r"keeps=(\S+) holding=([01])", ticked.stdout.strip())
    assert said, ticked.stdout + ticked.stderr
    assert said.group(2) == str(int(moving))
    log = tmp_path / "desk-video.log"
    recorded = log.read_text(encoding="utf-8") if log.exists() else ""
    assert (" video=1 " in recorded) == moving, recorded
    if moving:
        assert said.group(1) != "-"
        assert recorded.count("\n") == 1  # one line a minute, not one a look


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("nope",),
        ("area", "1,2"),
        ("area", "x"),
        ("due", "1"),
        ("keeps", "x", "1"),
        ("hears", "1"),
        ("holds", "1"),
        ("tick", "x", "1,1,1,1", "700", "600", "1"),
        ("steady", "zz"),
    ],
)
def test_bad_arguments(exe, args):
    assert run(exe, *args).returncode == BAD
