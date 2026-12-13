"""`checks/bp_restarts.py`: the measurement behind the `big-picture-restart` acceptance check.

It must count a quit of the game answered by an open of Big Picture before its close, and
nothing else, from the helper's own log lines.
"""

import importlib.util
import os
import sys
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "bp_restarts.py"
spec = importlib.util.spec_from_file_location("bp_restarts_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
bp_restarts = importlib.util.module_from_spec(spec)
sys.modules["bp_restarts_check"] = bp_restarts
spec.loader.exec_module(bp_restarts)

EPOCH = datetime(2026, 12, 12, 20, 0, 0)

# 2026-12-12 20:19-20:27 from the real log, trimmed: two quick relaunches, then a quit
# answered by the stale open at once.
DOUBLE = """\
2026-12-12 20:19:42.976 INFO  helper[30468] game closed -> restarting Big Picture
2026-12-12 20:19:46.970 INFO  helper[30468] steam://close/bigpicture
2026-12-12 20:19:50.000 INFO  helper[30468] game screen -> tv (a new game session)
2026-12-12 20:21:31.967 INFO  helper[30468] game closed -> restarting Big Picture
2026-12-12 20:21:31.967 INFO  helper[30468] steam://open/bigpicture
2026-12-12 20:21:35.961 INFO  helper[30468] steam://close/bigpicture
2026-12-12 20:21:40.954 INFO  helper[30468] steam://open/bigpicture
"""

# The same quits with the fix: the relaunch drops the pending open.
FIXED = """\
2026-12-12 20:19:42.976 INFO  helper[30468] game closed -> restarting Big Picture
2026-12-12 20:19:46.970 INFO  helper[30468] steam://close/bigpicture
2026-12-12 20:19:50.000 INFO  helper[30468] game screen -> tv (a new game session)
2026-12-12 20:21:31.967 INFO  helper[30468] game closed -> restarting Big Picture
2026-12-12 20:21:34.961 INFO  helper[30468] steam://close/bigpicture
2026-12-12 20:21:38.954 INFO  helper[30468] steam://open/bigpicture
"""


def counted(text: str, since: datetime = EPOCH) -> tuple[int, int]:
    return bp_restarts.count(bp_restarts.events(text.splitlines(), since))


def test_the_double_restart_seen_on_the_tv_is_counted():
    assert counted(DOUBLE) == (1, 1)


def test_the_fixed_sequence_counts_none():
    assert counted(FIXED) == (0, 1)


def test_a_quit_with_its_own_open_seven_seconds_on_is_not_a_double():
    text = (
        "2026-12-12 20:30:00.000 INFO  helper[1] game closed -> restarting Big Picture\n"
        "2026-12-12 20:30:03.000 INFO  helper[1] steam://close/bigpicture\n"
        "2026-12-12 20:30:07.000 INFO  helper[1] steam://open/bigpicture\n"
    )
    assert counted(text) == (0, 0)


def test_lines_of_another_role_or_pid_do_not_count():
    text = (
        "2026-12-12 20:30:00.000 INFO  helper[1] game closed -> restarting Big Picture\n"
        "2026-12-12 20:30:00.500 INFO  helper[2] steam://open/bigpicture\n"
        "2026-12-12 20:30:00.600 INFO  bp-restart[1] steam://open/bigpicture\n"
    )
    assert counted(text) == (0, 0)


def test_lines_before_since_do_not_count():
    assert counted(DOUBLE, since=datetime(2026, 12, 12, 20, 22)) == (0, 0)


def test_since_is_the_later_of_a_day_ago_and_the_build(tmp_path):
    now = datetime(2026, 12, 12, 21, 0)
    assert bp_restarts.since_of(None, now) == now - timedelta(hours=24)
    assert bp_restarts.since_of(tmp_path / "missing.exe", now) == now - timedelta(hours=24)
    exe = tmp_path / "TvShell.exe"
    exe.write_bytes(b"")
    built = datetime(2026, 12, 12, 20, 0)
    os.utime(exe, (built.timestamp(), built.timestamp()))
    assert bp_restarts.since_of(exe, now) == built


def test_report_reads_both_logs(tmp_path, capsys):
    (tmp_path / "tvshell.old.log").write_text(DOUBLE, encoding="utf-8")
    (tmp_path / "tvshell.log").write_text(
        "2026-12-12 20:40:00.000 INFO  helper[30468] game closed -> restarting Big Picture\n"
        "2026-12-12 20:40:00.100 INFO  helper[30468] steam://open/bigpicture\n",
        encoding="utf-8",
    )
    assert bp_restarts.report(tmp_path, None, datetime(2026, 12, 12, 21, 0)) == 0
    assert capsys.readouterr().out.splitlines() == ["double_restarts = 2", "quick_relaunches = 1"]


def test_the_check_bounds_what_the_script_prints():
    check = tomllib.loads(
        (REPO / "checks" / "big-picture-restart.toml").read_text(encoding="utf-8")
    )
    assert check["measure"]["double_restarts"] == {"max": 0}
    assert "bp_restarts.py" in check["run"][0]
