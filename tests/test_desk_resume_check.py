"""`checks/desk_resume.py`: the measurement behind the `desk-resume` acceptance check.

It must see the standby the helper ordered as the PC woke (2026-12-20, 12-22 and 12-23), and
count as the case only a wake whose last input was older than the monitor timeout.
"""

import importlib.util
import sys
import tomllib
from datetime import datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "desk_resume.py"
spec = importlib.util.spec_from_file_location("desk_resume_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
check = importlib.util.module_from_spec(spec)
sys.modules["desk_resume_check"] = check
spec.loader.exec_module(check)

EPOCH = datetime(2026, 12, 20)

# The real log, trimmed: the old helper on a wake from sleep, then a genuine standby.
FAULT = """\
2026-12-20 14:11:04.282 INFO  helper[26536] power: Resume
2026-12-20 14:11:04.518 INFO  helper[26536] Windows turned the displays on
2026-12-20 14:11:04.839 INFO  helper[26536] desk idle and the displays held on -> desk monitor to standby
"""
GENUINE = """\
2026-12-25 14:03:00.000 INFO  helper[28764] Windows turned the displays on
2026-12-25 14:37:53.157 INFO  helper[28764] desk idle, ahead of Windows' timeout -> second desk monitor to standby
2026-12-25 14:38:53.451 INFO  helper[28764] desk idle and the displays held on -> desk monitor to standby
"""


def lit(idle: int, timeout: int = 600, role: str = "helper") -> str:
    return (
        f"2026-12-26 09:00:00.100 INFO  {role}[7] displays lit again -> the desk's idle time starts"
        f" now (last input {idle} s ago, monitor timeout {timeout} s)\n"
    )


def measured(log: str, since: datetime | None = EPOCH) -> tuple[int, int]:
    found = check.measure(log.splitlines(), since)
    return found["wakes_after_long_idle"], found["standbys_on_waking"]


def test_the_standby_on_waking_is_seen_and_a_genuine_one_is_not():
    assert measured(FAULT) == (0, 1)
    assert measured(GENUINE) == (0, 0)


def test_what_came_before_the_install_never_counts():
    assert measured(FAULT, datetime(2026, 12, 21)) == (0, 0)
    # no install time: from the fixed helper's first line
    assert measured(FAULT, None) == (0, 0)
    assert measured(FAULT + lit(5000), None) == (1, 0)


@pytest.mark.parametrize(
    ("line", "wakes"),
    [
        (lit(630), 1),
        (lit(629), 0),  # the old helper would have done nothing
        (lit(0), 0),  # the mouse or a key woke the displays
        (lit(5000, timeout=0), 0),  # the plan never switches them off
        (lit(5000, role="desk-blank"), 0),  # a test's own
    ],
)
def test_only_a_wake_after_a_long_idle_is_the_case(line, wakes):
    assert measured(line) == (wakes, 0)


def test_the_messages_are_the_helpers_own():
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    assert '"displays lit again -> the desk\'s idle time starts now (last input "' in source
    assert '" s ago, monitor timeout "' in source
    assert source.count(check.STANDBY + '"') == 2
    assert check.SCREENS_ON.removesuffix("on") + '"' in source


def test_report_counts_from_the_install_and_survives_no_log(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DEVKIT_ACCEPTANCE_SINCE", "2026-12-20T00:00:00")
    assert check.main(["report", str(tmp_path)]) == 0
    assert "standbys_on_waking = 0" in capsys.readouterr().out
    (tmp_path / "tvshell.log").write_text(FAULT, encoding="utf-8")
    assert check.main(["report", str(tmp_path)]) == 0
    assert "standbys_on_waking = 1" in capsys.readouterr().out
    monkeypatch.delenv("DEVKIT_ACCEPTANCE_SINCE")
    assert check.main(["report", str(tmp_path)]) == 0
    assert "standbys_on_waking = 0" in capsys.readouterr().out


def test_the_check_bounds_both_readings():
    spec_toml = tomllib.loads((REPO / "checks" / "desk-resume.toml").read_text(encoding="utf-8"))
    assert spec_toml["case"] == "wakes_after_long_idle"
    assert spec_toml["measure"] == {
        "wakes_after_long_idle": {"min": 1},
        "standbys_on_waking": {"max": 0},
    }
