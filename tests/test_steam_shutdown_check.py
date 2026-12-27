"""`checks/steam_shutdown.py`: the measurement behind the `steam-shutdown` acceptance check.

It must see every way a shutdown stops on the owner, whichever program it stops on, and not
mistake a shutdown without Steam for a pass.
"""

import importlib.util
import json
import os
import sys
import tomllib
from datetime import datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "steam_shutdown.py"
HELPER_SOURCE = REPO / "helper" / "TvShell.cs"
spec = importlib.util.spec_from_file_location("steam_shutdown_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
steam_shutdown = importlib.util.module_from_spec(spec)
sys.modules["steam_shutdown_check"] = steam_shutdown
spec.loader.exec_module(steam_shutdown)

SINCE = datetime(2026, 12, 22)
NOW = datetime(2026, 12, 22, 10)
WEBHELPER = r"C:\Program Files (x86)\Steam\bin\cef\cef.win64\steamwebhelper.exe"


def event(time, provider, number, message=""):
    return {"t": f"2026-12-22T{time}", "provider": provider, "id": number, "message": message}


def delay(program, time="00:20:47"):
    said = f"Process {program} is delaying system shutdown after 5000 milliseconds."
    return event(time, "winsrvext", 100, said)


def veto(program, time="00:20:49"):
    said = f"The following application attempted to veto the shutdown: {program}."
    return event(time, "Microsoft-Windows-Winsrv", 10001, said)


START = event("00:20:40", "User32", 1074, "The process Explorer.EXE has initiated")
END = event("00:20:51", "Microsoft-Windows-TerminalServices-LocalSessionManager", 23)

UP_LOG = '[2026-12-21 11:02:07] Startup - Steam Client launched with: "steam.exe" -silent\n'
HTML_LOG = (
    "[2026-12-22 00:20:48] Restart webhelper process, counter 2\n"
    "[2026-12-22 00:20:48] Shutting down webhelper process 26488\n"
)
EXIT_LOG = "[2026-12-22 00:20:50] Shutdown\n"
CLOSED = "2026-12-22 00:20:50.412 INFO  helper[29284] Steam closed in 8120 ms\n"
ABSENT = (
    "2026-12-22 00:20:41.100 INFO  helper[29284] "
    "Windows is ending the session; Steam is not running\n"
)

CLEAN = {
    "shutdowns_with_steam": 1,
    "webhelper_delays": 0,
    "webhelper_restarts": 0,
    "programs_in_the_way": 0,
    "steam_not_closed_first": 0,
    "shutdowns_unfinished": 0,
    "longest_shutdown_seconds": 11,
    "delayed_by": [],
}


def ledger_of(events, steam="", helper=""):
    return steam_shutdown.merge(
        steam_shutdown.readings(events),
        [
            *steam_shutdown.log_entries(
                steam.splitlines(), steam_shutdown.STEAM_LINE, steam_shutdown.STEAM_KINDS
            ),
            *steam_shutdown.log_entries(
                helper.splitlines(), steam_shutdown.HELPER_LINE, steam_shutdown.HELPER_KINDS
            ),
        ],
    )


def counted(*events, steam="", helper="", since=SINCE, now=NOW):
    return steam_shutdown.count(ledger_of(events, steam, helper), since, now)


def bounds():
    return tomllib.loads((REPO / "checks" / "steam-shutdown.toml").read_text(encoding="utf-8"))


def missed(found):
    """The check's upper bounds that `found` is over."""
    return {n for n, b in bounds()["measure"].items() if "max" in b and found[n] > b["max"]}


def test_the_shutdown_the_owner_reported_is_counted_every_way():
    # 2026-12-22 00:20 as this PC logged it, before the helper closed Steam.
    found = counted(
        START, delay(WEBHELPER), veto("steam.exe"), END, steam=UP_LOG + HTML_LOG + EXIT_LOG
    )
    assert found == {
        **CLEAN,
        "webhelper_delays": 1,
        "webhelper_restarts": 1,
        "programs_in_the_way": 2,
        "steam_not_closed_first": 1,
        "delayed_by": ["steam.exe", "steamwebhelper.exe"],
    }


def test_a_clean_shutdown_counts_as_the_case_and_nothing_else():
    found = counted(START, END, steam=UP_LOG + EXIT_LOG, helper=CLOSED)
    assert found == CLEAN
    assert missed(found) == set()


@pytest.mark.parametrize(
    "stopped_by", [delay(r"C:\Program Files (x86)\Steam\steam.exe"), veto("other.exe")]
)
def test_any_program_in_the_way_misses_the_check(stopped_by):
    found = counted(START, stopped_by, END, steam=UP_LOG + EXIT_LOG, helper=CLOSED)
    assert missed(found) == {"programs_in_the_way"}


def test_every_message_windows_names_a_program_in_is_read():
    package = event("00:20:47", "winsrvext", 101, "")
    package["message"] = (
        r"Process C:\Apps\notes.exe from package Notes_1.0 is delaying system shutdown after 5000 ms"
    )
    hung = event("00:20:48", "Microsoft-Windows-Winsrv", 10002)
    hung["message"] = "The following application was terminated because it was hung: stuck.exe."
    unread = event("00:20:49", "winsrvext", 100, None)
    assert counted(START, package, hung, unread, END)["delayed_by"] == [
        "a program not named",
        "notes.exe",
        "stuck.exe",
    ]


def test_an_event_of_another_provider_with_the_same_number_is_not_read():
    assert steam_shutdown.readings([event("00:20:47", "Bonjour Service", 100, "x")]) == []


HELPER_DELAY = delay(r"C:\Users\x\TvShell\TvShell.exe")


def test_the_helper_waiting_for_a_steam_that_closes_is_not_in_the_way():
    found = counted(START, HELPER_DELAY, END, steam=UP_LOG + EXIT_LOG, helper=CLOSED)
    assert found == {**CLEAN, "delayed_by": ["tvshell.exe"]}


def test_the_helper_waiting_for_a_steam_that_does_not_close_is_in_the_way():
    found = counted(START, HELPER_DELAY, END, steam=UP_LOG)
    assert missed(found) == {"programs_in_the_way", "steam_not_closed_first"}


def test_a_steam_windows_ended_without_a_trace_is_still_the_case():
    # 2026-12-17: no exit of Steam's own in its log, and nothing named.
    found = counted(START, END, steam=UP_LOG)
    assert (found["shutdowns_with_steam"], found["steam_not_closed_first"]) == (1, 1)


def test_a_steam_gone_without_its_own_exit_is_not_clean():
    assert counted(START, END, steam=UP_LOG, helper=CLOSED)["steam_not_closed_first"] == 1


def test_a_steam_gone_before_the_helper_looked_is_clean():
    assert counted(START, END, steam=UP_LOG + EXIT_LOG, helper=ABSENT) == CLEAN


def test_the_helpers_tests_writing_to_its_log_do_not_count():
    tests = CLOSED.replace("helper[", "session-end[")
    assert counted(START, END, steam=EXIT_LOG, helper=tests)["steam_not_closed_first"] == 1


@pytest.mark.parametrize(
    ("steam", "helper"),
    [
        ("", ""),
        (UP_LOG, ABSENT),
        (UP_LOG + EXIT_LOG.replace("00:20:50", "00:19:50"), ""),  # closed by hand before
        (UP_LOG + HTML_LOG.replace("00:20:48", "00:30:48"), ABSENT),
    ],
)
def test_a_shutdown_without_steam_is_not_the_case(steam, helper):
    found = counted(START, END, steam=steam, helper=helper)
    assert (found["shutdowns_with_steam"], found["steam_not_closed_first"]) == (0, 0)


def test_a_steam_taken_down_with_an_earlier_session_is_not_running_at_the_next():
    earlier = {**END, "t": "2026-12-21T23:00:00"}
    assert counted(earlier, START, END, steam=UP_LOG)["shutdowns_with_steam"] == 0


def test_steams_updater_restarting_it_within_a_second_leaves_it_running():
    # 2026-12-22 22:27:19, both lines.
    again = UP_LOG.replace("Startup", "Shutdown", 1).replace(" - Steam Client", "") + UP_LOG
    assert counted(START, END, steam=again)["shutdowns_with_steam"] == 1


def test_a_shutdown_held_until_somebody_came_back_is_seen_whole():
    late = delay("other.exe", "00:25:00")
    found = counted(
        START, late, {**END, "t": "2026-12-22T00:30:40"}, steam=UP_LOG + EXIT_LOG, helper=CLOSED
    )
    assert found["longest_shutdown_seconds"] == 600
    assert missed(found) == {"longest_shutdown_seconds", "programs_in_the_way"}


def test_a_shutdown_that_never_ended_the_session_misses_the_check():
    assert "shutdowns_unfinished" in missed(counted(START))
    # Nor does the end of a later one finish it.
    later = [{**START, "t": "2026-12-22T01:00:00"}, {**END, "t": "2026-12-22T01:00:09"}]
    assert counted(START, *later)["shutdowns_unfinished"] == 1


def test_a_shutdown_under_way_is_not_judged_yet():
    assert steam_shutdown.shutdowns(ledger_of([START]), SINCE, datetime(2026, 12, 22, 0, 21)) == []


def test_two_starts_logged_for_one_shutdown_are_one():
    twice = event("00:20:42", "User32", 1074, "again")
    assert counted(START, twice, END, steam=UP_LOG + EXIT_LOG, helper=CLOSED) == CLEAN


def test_the_count_starts_at_the_helper_installed_last(tmp_path):
    helper = tmp_path / "TvShell.exe"
    helper.touch()
    built = datetime(2026, 12, 28, 9)
    os.utime(helper, (built.timestamp(), built.timestamp()))
    assert steam_shutdown.counted_from(datetime(2026, 12, 25, 15), helper) == built
    later = datetime(2026, 12, 29)
    assert steam_shutdown.counted_from(later, helper) == later


def test_a_shutdown_before_since_does_not_count():
    late = datetime(2026, 12, 22, 22, 30)
    found = counted(START, delay(WEBHELPER), END, steam=UP_LOG + HTML_LOG, since=late)
    assert not any(found.values())


def test_a_ledger_of_the_first_version_is_read():
    old = [
        {"t": "2026-12-22T00:20:40", "program": ""},
        {"t": "2026-12-22T00:20:47", "program": WEBHELPER},
    ]
    assert steam_shutdown.merge(old, []) == ledger_of([START, delay(WEBHELPER)])


def test_the_ledger_keeps_what_the_logs_forgot(tmp_path, capsys):
    logs, helper, ledger = tmp_path / "logs", tmp_path / "helper", tmp_path / "state" / "e.json"
    logs.mkdir()
    helper.mkdir()
    (logs / "steamui_html.txt").write_text(HTML_LOG, encoding="utf-8")
    (logs / "bootstrap_log.txt").write_text(UP_LOG + EXIT_LOG, encoding="utf-8")
    (helper / "tvshell.log").write_text(CLOSED, encoding="utf-8")
    events = [START, delay(WEBHELPER), END]
    assert steam_shutdown.report(logs, helper, ledger, SINCE, events) == 0
    first = capsys.readouterr().out
    for log in [*logs.iterdir(), *helper.iterdir()]:
        log.unlink()
    assert steam_shutdown.report(logs, helper, ledger, SINCE, []) == 0
    assert capsys.readouterr().out == first
    assert "webhelper_delays = 1" in first.splitlines()
    assert "steam_not_closed_first = 0" in first.splitlines()
    assert len(json.loads(ledger.read_text(encoding="utf-8"))) == 7


@pytest.mark.parametrize("there", ["logs", "helper"])
def test_missing_logs_fail_rather_than_pass(tmp_path, there):
    (tmp_path / there).mkdir()
    code = steam_shutdown.report(
        tmp_path / "logs", tmp_path / "helper", tmp_path / "l.json", SINCE, [START]
    )
    assert code == 1


def test_the_helper_still_writes_the_lines_the_check_reads():
    source = HELPER_SOURCE.read_text(encoding="utf-8")
    for line in steam_shutdown.HELPER_KINDS:
        assert f'Cfg.Log("{line}' in source


def test_the_check_bounds_every_number_the_script_prints():
    check = bounds()
    assert set(check["measure"]) == set(counted()) - {"delayed_by"}
    assert check["measure"].pop(check["case"]) == {"min": 1}
    assert all(set(bound) == {"max"} for bound in check["measure"].values())
