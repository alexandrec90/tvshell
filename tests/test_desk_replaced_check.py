"""`checks/desk_replaced.py`: the measurement behind the `desk-replaced` acceptance check.

It must see the fault of 2026-12-25 21:22 (the helper replaced while the second Dell was in the
standby it had ordered, and nothing waking the Dell) and tell it from a wake that worked.
"""

import importlib.util
import sys
import tomllib
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "desk_replaced.py"
spec = importlib.util.spec_from_file_location("desk_replaced_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
check = importlib.util.module_from_spec(spec)
sys.modules["desk_replaced_check"] = check
spec.loader.exec_module(check)

EARLIER = datetime(2026, 12, 25)
LATER = datetime(2026, 12, 26)


def line(at: str, pid: int, message: str, role: str = "helper") -> str:
    return f"2026-12-25 {at}.000 INFO  {role}[{pid}] {message}"


def lit(at: str, idle: int = 0) -> str:
    said = "displays lit again -> the desk's idle time starts now"
    return line(at, 2, f"{said} (last input {idle} s ago, monitor timeout 600 s)")


OLD = line("20:00:00", 1, check.REMEMBERS + "none")
STANDBY = line(
    "21:17:04", 1, "desk idle, ahead of Windows' timeout -> second desk monitor to standby"
)
NEW = line("21:20:44", 2, check.REMEMBERS + "the second")
FOCUS = line("21:30:00", 2, "focus -> explorer[1] on desk")
WOKEN = line("21:22:20", 2, check.WOKEN)


def measured(*log: str, since: datetime = EARLIER, now: datetime = LATER) -> tuple[int, int]:
    found = check.measure(log, since, now)
    return found["woken_after_replacement"], found["left_dark_after_replacement"]


def test_the_fault_is_seen_and_a_wake_is_not_one():
    assert measured(OLD, STANDBY, NEW, lit("21:22:14"), FOCUS) == (0, 1)
    assert measured(OLD, STANDBY, NEW, lit("21:22:14")) == (0, 1)  # nothing logged since
    assert measured(OLD, STANDBY, NEW, lit("21:22:14"), WOKEN, FOCUS) == (1, 0)
    # the wake may be confirmed before Windows says the displays are lit
    assert measured(OLD, STANDBY, NEW, WOKEN, lit("21:22:21"), FOCUS) == (1, 0)


def test_a_wake_still_under_way_is_not_yet_a_fault():
    soon = datetime(2026, 12, 25, 21, 22, 40)
    assert measured(OLD, STANDBY, NEW, lit("21:22:14"), now=soon) == (0, 0)


def test_displays_lit_with_nobody_there_are_nobody_coming_back():
    assert measured(OLD, STANDBY, NEW, lit("21:22:14", idle=900), FOCUS) == (0, 0)


def test_only_a_standby_another_helper_ordered_is_the_case():
    own = line("21:22:20", 1, check.WOKEN)
    assert measured(OLD, STANDBY, own, NEW, lit("21:22:24"), FOCUS) == (0, 0)
    closed = line("21:20:00", 1, "helper closing (chosen)")
    assert measured(OLD, STANDBY, closed, NEW, lit("21:22:14"), FOCUS) == (0, 0)


def test_a_standby_by_a_helper_without_the_fix_never_counts():
    assert measured(STANDBY, NEW, lit("21:22:14"), FOCUS) == (0, 0)


def test_it_counts_by_when_somebody_came_back():
    # the install replaced the helper after the standby: the standby is older than `since`
    installed = datetime(2026, 12, 25, 21, 20, 40)
    assert measured(OLD, STANDBY, NEW, lit("21:22:14"), WOKEN, since=installed) == (1, 0)
    assert measured(OLD, STANDBY, NEW, lit("21:22:14"), FOCUS, since=LATER) == (0, 0)


def test_the_messages_are_the_helpers_own():
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    assert source.count(check.STANDBY + '"') == 2
    for said in (check.REMEMBERS, check.WOKEN, check.WOKEN_FIRST, check.CLOSING):
        assert f'Cfg.Log("{said}"' in source, said
    assert 'Cfg.Log("displays lit again -> ' in source


def test_report_reads_the_log_and_survives_none(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("DEVKIT_ACCEPTANCE_SINCE", raising=False)
    assert check.main(["report", str(tmp_path)]) == 0
    assert "left_dark_after_replacement = 0" in capsys.readouterr().out
    log = "\n".join([OLD, STANDBY, NEW, lit("21:22:14"), WOKEN])
    (tmp_path / "tvshell.log").write_text(log, encoding="utf-8")
    assert check.main(["report", str(tmp_path)]) == 0
    assert "woken_after_replacement = 1" in capsys.readouterr().out
    monkeypatch.setenv("DEVKIT_ACCEPTANCE_SINCE", "2026-12-26T00:00:00")
    assert check.main(["report", str(tmp_path)]) == 0
    assert "woken_after_replacement = 0" in capsys.readouterr().out


def test_the_check_bounds_both_readings():
    found = tomllib.loads((REPO / "checks" / "desk-replaced.toml").read_text(encoding="utf-8"))
    assert found["case"] == "woken_after_replacement"
    assert found["measure"] == {
        "woken_after_replacement": {"min": 1},
        "left_dark_after_replacement": {"max": 0},
    }
