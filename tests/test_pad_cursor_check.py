"""`checks/pad_cursor.py`: the measurement behind the `pad-cursor` acceptance check."""

from __future__ import annotations

import importlib.util
import os
import sys
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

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
2026-12-16 20:00:02.000 cursor hidden
2026-12-16 20:00:03.000 cursor shown on the TV at -2500,300
2026-12-16 20:00:04.000 press left alone: cursor shown off the TV
2026-12-16 20:00:05.000 cursor mouse used: back on the desk at 100,100
2026-12-16 20:00:06.000 cursor mouse used: still on the TV at -2500,300
not a trace line
"""


def test_counts_each_reading_since_the_install():
    assert pad_cursor.count(TRACE.splitlines(), datetime(2026, 12, 16, 19, 30)) == {
        "cursor_shown_on_tv": 2,
        "cursor_shown_off_tv": 0,
        "mouse_left_on_tv": 1,
        "mouse_took_it_back": 1,
    }


def test_the_owners_fault_is_counted():
    found = pad_cursor.count(TRACE.splitlines(), datetime(2026, 12, 16, 18, 0))
    assert found["cursor_shown_off_tv"] == 1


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
    assert "cursor_shown_on_tv = 4" in capsys.readouterr().out


def test_report_with_no_trace_prints_zeros(tmp_path, capsys):
    assert pad_cursor.report(tmp_path, None, NOW) == 0
    assert "cursor_shown_on_tv = 0" in capsys.readouterr().out


def test_the_check_bounds_what_the_script_prints():
    check = tomllib.loads((REPO / "checks" / "pad-cursor.toml").read_text(encoding="utf-8"))
    assert "pad_cursor.py" in check["run"][0]
    assert set(check["measure"]) <= set(pad_cursor.READINGS.values())
    assert "min" in check["measure"][check["case"]]


def test_the_helper_writes_the_lines_the_script_counts():
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    for words in pad_cursor.READINGS:
        assert f'"{words}' in source, f"the helper never traces {words!r}"
