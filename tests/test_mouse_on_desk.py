"""Who has Windows' one cursor: the desk's mouse, or the controller in the game on the TV
(``GameCursor`` and ``Helper.KeepMouseOnDesk``).

Two regressions pull against each other:

- 2026-12-11: the helper stood aside while the game was on the TV and focused, the game
  clipped the cursor to its own window, and neither desk monitor could be reached with the
  mouse. So a hand on the mouse always wins, at once.
- 2026-12-16: the cursor then never left the desk, and the pointer the controller moves in
  the game's menus is that same cursor: it slid along the second Dell's edge, and the TV
  showed none. So the controller has it while the mouse is still.

The decision runs through the exe's ``game-cursor`` mode: exit 1 is the game has it.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "helper" / "TvShell.cs"
BAD = 254
NEVER = "999999"

COVERS = (
    "GameCursor.Lend",
    "GameCursor.Listen",
    "GameCursor.PadUsed",
    "GameCursor.Cli",
    "mode:game-cursor",
)


def full(right: int = 0, shared: int = 0, left: int = 0, x: int = 2048, y: int = 2048) -> str:
    """A full controller report as hex: three button bytes, then the left stick's two axes."""
    stick = [x & 0xFF, (x >> 8) | ((y & 0x0F) << 4), y >> 4]
    return bytes([0x30, 0, 0, right, shared, left, *stick, 0, 8, 128]).hex()


def run(exe: Path, *args: str) -> int:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "game-cursor", *args], capture_output=True, check=False, timeout=30
    ).returncode


@pytest.mark.parametrize(
    ("game_has_tv", "since_mouse", "since_pad", "lent"),
    [
        ("1", NEVER, "0", 1),  # playing with the controller, the mouse untouched (2026-12-16)
        ("1", "60", "30", 1),  # ...still, half a minute after the last press
        # back to the stick 3 s after the mouse: a 5 s wait left it on the Dell (20:01:21)
        ("1", "3", "0", 1),
        ("1", "0.5", "0", 1),  # the mouse just long enough still
        ("1", "0", "0", 0),  # a hand on the mouse, the stick moving too (2026-12-11)
        ("1", "0.3", "0", 0),  # the mouse hardly stopped
        ("1", "30", "60", 0),  # the mouse was used last: it keeps the cursor
        ("1", "30", "30", 0),
        ("0", NEVER, "0", 0),  # the game is not focused on the TV
    ],
)
def test_lend(exe, game_has_tv, since_mouse, since_pad, lent):
    assert run(exe, "lend", game_has_tv, since_mouse, since_pad) == lent


@pytest.mark.parametrize("args", [(), ("lend",), ("lend", "1", "x", "0"), ("nope",)])
def test_bad_arguments(exe, args):
    assert run(exe, *args) == BAD


def test_windows_accepts_listening_to_the_mouse_and_stopping(exe):
    assert run(exe, "listen") == 0


@pytest.mark.parametrize(
    ("report", "used"),
    [
        (full(), 0),  # at rest
        (full(x=2300, y=1850), 0),  # drift
        (full(x=2700), 1),  # a gentle push, short of what counts as a press
        (full(x=100), 1),
        (full(y=1400), 1),
        (full(y=4000), 1),
        (full(right=0x08), 1),
        (full(left=0x01), 1),
        (full(shared=0x02), 1),
        (full(shared=0x10), 0),  # Home opens Steam's menu
        (full(shared=0x80), 0),  # not a button
        ("3f000008", 0),
        ("3f020008", 1),
        ("3f000002", 1),
        ("21000000", 0),
    ],
)
def test_pad_used(exe, report, used):
    assert run(exe, "pad", report) == used


def test_the_trace_does_not_judge_the_rule_by_its_own_wait():
    # The 5 s the cursor was stranded on the Dell went unrecorded: the trace skipped the same 5 s.
    body = code_only(method_body(SOURCE.read_text(encoding="utf-8"), "KeepMouseOnDesk"))
    plays = next(line for line in body.splitlines() if "bool padPlays" in line)
    assert "MouseStill" not in plays


def method_body(text: str, name: str) -> str:
    """The body of `Helper`'s own `name`: other windows in the file have methods of the same name."""
    helper = re.search(r"^class Helper\b", text, re.MULTILINE)
    assert helper, f"class Helper not found in {SOURCE.name}"
    start = re.compile(rf"void {name}\([^)]*\)\s*\{{").search(text, helper.end())
    assert start, f"Helper.{name} not found in {SOURCE.name}"
    depth, i = 1, start.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[start.end() : i - 1]


def code_only(body: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in body.splitlines())


def test_a_method_is_read_from_the_helper_not_from_an_earlier_window():
    text = (
        "static class A {\n    sealed class Window : Form {\n"
        "        void WndProc(ref Message m) { other(); }\n    }\n}\n"
        "class Helper : Form {\n    void WndProc(ref Message m) { if (x) { ours(); } }\n}\n"
    )
    assert method_body(text, "WndProc").strip() == "if (x) { ours(); }"


def test_the_game_has_the_cursor_only_by_the_tested_decision():
    body = code_only(method_body(SOURCE.read_text(encoding="utf-8"), "KeepMouseOnDesk"))
    assert "bool lend = heard && GameCursor.Lend(" in body
    assert "lend ? tvBounds : d" in body
    assert "ClipCursor" in body


def test_a_real_mouse_movement_takes_the_cursor_back_without_waiting_for_the_timer():
    body = code_only(method_body(SOURCE.read_text(encoding="utf-8"), "WndProc"))
    assert "lastMouse = DateTime.Now; if (cursorLent) KeepMouseOnDesk();" in body
