"""`checks/pad_cursor.py`: the measurement behind the `pad-cursor` acceptance check."""

from __future__ import annotations

import importlib.util
import os
import sys
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "checks" / "pad_cursor.py"
spec = importlib.util.spec_from_file_location("pad_cursor_check", SCRIPT)
assert spec and spec.loader
pad_cursor = importlib.util.module_from_spec(spec)
sys.modules["pad_cursor_check"] = pad_cursor
spec.loader.exec_module(pad_cursor)

NOW = datetime(2026, 12, 16, 21, 0)
TRACE = """\
2026-12-16 19:00:00.000 cursor shown off the TV at -1920,384
2026-12-16 20:00:00.000 cursor lent to the game
2026-12-16 20:00:00.001 cursor shown on the TV at -2560,384
2026-12-16 20:00:01.000 pad   full LS-left
2026-12-16 20:00:02.000 cursor hidden at -2700,384
2026-12-16 20:00:03.000 cursor shown on the TV at -2500,300
2026-12-16 20:00:04.000 press left alone: cursor shown off the TV
2026-12-16 20:00:05.000 cursor mouse used: back on the desk at 100,100
2026-12-16 20:00:06.000 cursor mouse used: still on the TV at -2500,300
not a trace line
"""
START = datetime(2026, 12, 16, 20, 0)
GAME = "press left alone: on top game on tv, game 0x20BB6, TV app 0x0 | focus game on tv 0x20BB6, Steam"
KODI = (
    "press left alone: on top kodi on tv, game 0x20BB6, TV app 0x99 | focus kodi on tv 0x99, Steam"
)


def counted(*events: tuple[float, str]) -> dict[str, int]:
    """The readings of a trace given as (seconds, "<kind> <what>")."""
    lines = []
    for seconds, said in events:
        when = START + timedelta(seconds=seconds)
        lines.append(f"{when:%Y-%m-%d %H:%M:%S}.{when.microsecond // 1000:03d} {said}")
    return pad_cursor.count(lines, START)


def test_counts_each_reading_since_the_install():
    assert pad_cursor.count(TRACE.splitlines(), datetime(2026, 12, 16, 19, 30)) == {
        "cursor_shown_on_tv": 1,
        "cursor_shown_off_tv": 0,
        "mouse_left_on_tv": 1,
        "mouse_took_it_back": 1,
        "stick_left_without_cursor": 0,
    }


def test_a_cursor_shown_off_the_tv_is_counted():
    found = pad_cursor.count(TRACE.splitlines(), datetime(2026, 12, 16, 18, 0))
    assert found["cursor_shown_off_tv"] == 1


def test_the_stick_used_while_the_desk_keeps_the_cursor_is_counted():
    # 2026-12-16 20:01:18-25, as the trace had it: no `cursor` line for the whole fault.
    found = counted(
        (0, "cursor lent to the game"),
        (18.682, "cursor mouse used: back on the desk at -1920,294"),
        (21.065, "pad   full LS-left"),
        (21.153, GAME),
        (21.306, "pad   full LS-left+LS-up"),
        (22.911, "pad   full B+LS-left"),
        (23.090, "pad   full -"),
        (23.390, "pad   full LS-left"),
        (23.878, "pad   full LS-left"),
        (25.249, "pad   full -"),
        (25.820, "cursor lent to the game"),
    )
    assert found["stick_left_without_cursor"] == 1
    assert found["cursor_shown_off_tv"] == 0  # what let the check pass


def test_a_stick_held_steadily_is_counted_when_the_cursor_is_lent():
    found = counted((0, "pad   full LS-left"), (0.1, GAME), (4, "cursor lent to the game"))
    assert found["stick_left_without_cursor"] == 1


@pytest.mark.parametrize(
    "events",
    [
        # lent within half a second of the mouse stopping
        [
            (0, "pad   full LS-left"),
            (0.1, GAME),
            (0.6, "cursor lent to the game"),
            (9, "pad   full -"),
        ],
        # two touches of the stick, with a rest between
        [
            (0, "pad   full LS-up"),
            (0.1, GAME),
            (0.2, "pad   full -"),
            (3, "pad   full LS-up"),
            (3.1, GAME),
        ],
        # another app on the TV has focus, or the desk took it
        [(0, "pad   full LS-up"), (0.1, KODI), (3, "pad   full -")],
        [(0, "pad   full LS-up"), (0.1, GAME), (1, "focus code on desk 0x1"), (3, "pad   full -")],
        # buttons only: nothing to move the cursor with
        [(0, "pad   full A"), (0.1, GAME), (3, "pad   full -")],
        # the helper stopped with the stick held
        [(0, "pad   full LS-up"), (0.1, GAME), (60, "pad   full -")],
    ],
)
def test_no_stick_left_without_the_cursor(events):
    assert counted(*events)["stick_left_without_cursor"] == 0


@pytest.mark.parametrize(
    ("shown_for", "to", "held", "menus"),
    [
        (9.1, "-2339,566", "LS-right", 1),  # the stash, 2026-12-16 20:11:53
        (0.1, "-2700,384", "LS-right", 0),  # a flash as the game takes focus
        (9.1, "-2560,384", "LS-right", 0),  # shown, and never moved
        (9.1, "-2339,566", "A", 0),  # not by the stick
    ],
)
def test_only_a_cursor_the_stick_moved_counts_as_shown(shown_for, to, held, menus):
    found = counted(
        (0, "cursor shown on the TV at -2560,384"),
        (0.05, f"pad   full {held}"),
        (shown_for, f"cursor hidden at {to}"),
    )
    assert found["cursor_shown_on_tv"] == menus


def test_a_pause_in_a_menu_is_the_same_menu():
    found = counted(
        (0, "cursor shown on the TV at -2560,384"),
        (1, "pad   full LS-left"),
        (20, "cursor shown on the TV at -2700,384"),
        (21, "cursor hidden at -2700,384"),
    )
    assert found["cursor_shown_on_tv"] == 1


def test_since_of(tmp_path):
    day_ago = NOW - timedelta(hours=24)
    assert pad_cursor.since_of(None, NOW) == day_ago
    assert pad_cursor.since_of(tmp_path / "missing.exe", NOW) == day_ago
    exe = tmp_path / "TvShell.exe"
    exe.write_bytes(b"")
    built = datetime(2026, 12, 16, 20, 0)
    os.utime(exe, (built.timestamp(), built.timestamp()))
    assert pad_cursor.since_of(exe, NOW) == built


def test_report_reads_both_trace_files(tmp_path, capsys):
    (tmp_path / "trace.old.log").write_text(TRACE, encoding="utf-8")
    (tmp_path / "trace.log").write_text(TRACE, encoding="utf-8")
    assert pad_cursor.report(tmp_path, None, NOW) == 0
    assert "cursor_shown_on_tv = 2" in capsys.readouterr().out


def test_report_with_no_trace_prints_zeros(tmp_path, capsys):
    assert pad_cursor.report(tmp_path, None, NOW) == 0
    assert "cursor_shown_on_tv = 0" in capsys.readouterr().out


def test_the_check_bounds_what_the_script_prints():
    check = tomllib.loads((REPO / "checks" / "pad-cursor.toml").read_text(encoding="utf-8"))
    assert "pad_cursor.py" in check["run"][0]
    assert set(check["measure"]) <= set(pad_cursor.count([], NOW))
    assert pad_cursor.STRANDED in check["measure"]
    assert check["case"] == pad_cursor.IN_MENU
    assert "min" in check["measure"][check["case"]]


def test_the_helper_writes_the_lines_the_script_counts():
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    own = (pad_cursor.LENT, pad_cursor.TAKEN, pad_cursor.SHOWN, pad_cursor.HIDDEN)
    for words in (*own, *pad_cursor.READINGS):
        assert f'"{words}' in source, f"the helper never traces {words!r}"
