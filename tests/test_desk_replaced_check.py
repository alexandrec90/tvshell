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
NEW = line("21:20:44", 2, check.REMEMBERS + "all but the primary")
STANDBY_ALL = line("21:17:04", 1, check.STANDBY_ALL)
NEW_ALL = line("21:20:44", 2, check.REMEMBERS + "all")
WAKING = line("21:22:14", 2, check.WAKING)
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


def each(at: str, states: str) -> str:
    return line(at, 2, check.EACH_AFTER_WAKE + states)


def test_after_a_standby_of_every_monitor_each_has_to_answer():
    before = (OLD, STANDBY_ALL, NEW_ALL, WAKING, WOKEN)
    assert measured(*before, each("21:22:24", "DISPLAY5=1,DISPLAY2=1")) == (1, 0)
    # "back on" is logged with one Dell silent, or still off: the owner's own symptom
    assert measured(*before, each("21:22:34", "DISPLAY5=1,DISPLAY2=-1")) == (0, 1)
    assert measured(*before, each("21:22:34", "DISPLAY5=4,DISPLAY2=1")) == (0, 1)
    assert measured(*before, FOCUS) == (0, 1)  # never read back
    assert measured(*before, each("21:22:24", "DISPLAY5=1")) == (0, 0)  # the other not listed


def test_the_second_monitors_standby_that_became_every_ones():
    later = line("21:21:00", 2, check.STANDBY_ALL)
    before = (OLD, STANDBY, NEW, later, WAKING, WOKEN)
    assert measured(*before, each("21:22:34", "DISPLAY5=1,DISPLAY2=-1")) == (0, 1)
    assert measured(*before, each("21:22:24", "DISPLAY5=1,DISPLAY2=1")) == (1, 0)


def test_a_desk_left_dark_while_the_tv_holds_the_displays_on():
    # Windows lights nothing then: only the helper's own wake says somebody is back
    assert measured(OLD, STANDBY_ALL, NEW_ALL, WAKING, FOCUS) == (0, 1)
    assert measured(OLD, STANDBY, NEW, WAKING, FOCUS) == (0, 1)
    assert measured(OLD, STANDBY, NEW, WAKING, WOKEN, FOCUS) == (1, 0)


def test_a_helper_that_does_not_know_of_the_standby_is_the_fault_at_once():
    forgot = line("21:20:44", 2, check.REMEMBERS + check.FORGOT)
    assert measured(OLD, STANDBY_ALL, forgot, FOCUS) == (0, 1)
    assert measured(OLD, STANDBY_ALL, forgot, lit("21:22:14"), FOCUS) == (0, 1)  # once
    assert measured(OLD, forgot, lit("21:22:14"), FOCUS) == (0, 0)  # there was none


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
    for said in (
        check.REMEMBERS,
        check.STANDBY_ALL,
        check.WAKING,
        check.WOKEN,
        check.WOKEN_FIRST,
        check.CLOSING,
    ):
        assert f'Cfg.Log("{said}"' in source, said
    assert f'"all but the primary" : "{check.FORGOT}"' in source
    assert '"desk monitors after the " + (wake ? "wake"' in source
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


def start(at: str, pid: int, built: str) -> str:
    return line(
        at, pid, f"helper started: C:\\TvShell\\TvShell.exe built 2026-12-25 {built}; displays x"
    )


def test_a_return_before_the_install_had_finished_counts():
    """The checker, 2026-12-27: an install ends minutes after it replaced the helper, once its
    tests have run, and the owner came back 90 s after the replacement."""
    before = (start("20:00:00", 1, "19:59"), OLD, STANDBY, start("21:20:44", 2, "21:20"), NEW)
    finished = datetime(2026, 12, 25, 21, 25, 14)
    assert measured(*before, lit("21:22:14"), FOCUS, since=finished) == (0, 1)
    assert measured(*before, lit("21:22:14"), WOKEN, FOCUS, since=finished) == (1, 0)
    # the same build started again before the install finished, by a restart of the PC say
    again = start("21:24:00", 3, "21:20")
    assert measured(*before, lit("21:22:14"), again, since=finished) == (0, 1)


def test_an_older_helpers_replacement_is_history():
    before = (start("20:00:00", 1, "19:59"), OLD, STANDBY, start("21:20:44", 2, "21:20"), NEW)
    newer = start("21:40:00", 3, "21:39")
    finished = datetime(2026, 12, 25, 21, 45)
    assert measured(*before, lit("21:22:14"), FOCUS, newer, since=finished) == (0, 0)
    # a build tried after the install is not the one the install put in place
    assert measured(
        *before, lit("21:22:14"), FOCUS, newer, since=datetime(2026, 12, 25, 21, 30)
    ) == (0, 1)


def test_the_start_line_is_the_helpers_own():
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    said = 'Cfg.Log("helper started: " + Application.ExecutablePath + " built " + built + "; '
    assert said in source
    assert 'ToString("yyyy-MM-dd HH:mm")' in source


def test_the_check_bounds_both_readings():
    found = tomllib.loads((REPO / "checks" / "desk-replaced.toml").read_text(encoding="utf-8"))
    assert found["case"] == "woken_after_replacement"
    assert found["measure"] == {
        "woken_after_replacement": {"min": 1},
        "left_dark_after_replacement": {"max": 0},
    }
