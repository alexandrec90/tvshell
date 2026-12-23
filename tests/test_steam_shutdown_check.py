"""`checks/steam_shutdown.py`: the measurement behind the `steam-shutdown` acceptance check.

It must count a shutdown Steam's web helper held up, or restarted in, and not mistake a
shutdown without Steam for a pass.
"""

import importlib.util
import json
import sys
import tomllib
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "steam_shutdown.py"
spec = importlib.util.spec_from_file_location("steam_shutdown_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
steam_shutdown = importlib.util.module_from_spec(spec)
sys.modules["steam_shutdown_check"] = steam_shutdown
spec.loader.exec_module(steam_shutdown)

SINCE = datetime(2026, 12, 22)
WEBHELPER = r"C:\Program Files (x86)\Steam\bin\cef\cef.win64\steamwebhelper.exe"

# 2026-12-22 00:20 as this PC logged it.
EVENTS = [
    {
        "t": "2026-12-22T00:20:47",
        "id": 100,
        "message": f"Process {WEBHELPER} is delaying system shutdown after 5000 milliseconds.",
    },
    {"t": "2026-12-22T00:20:40", "id": 1074, "message": "The process Explorer.EXE has initiated"},
]
HTML_LOG = (
    "[2026-12-22 00:20:48] Restart webhelper process, counter 2\n"
    "[2026-12-22 00:20:48] Shutting down webhelper process 26488\n"
)
EXIT_LOG = "[2026-12-22 00:20:50] Shutdown\n"


def counted(events=EVENTS, html="", exits="", since=SINCE):
    return steam_shutdown.count(
        steam_shutdown.merge([], steam_shutdown.readings(events)),
        steam_shutdown.steam_times(html.splitlines(), steam_shutdown.RESTART),
        steam_shutdown.steam_times(exits.splitlines(), "Shutdown"),
        since,
    )


def test_the_shutdown_the_owner_reported_is_counted_both_ways():
    assert counted(html=HTML_LOG, exits=EXIT_LOG) == {
        "shutdowns_with_steam": 1,
        "webhelper_delays": 1,
        "webhelper_restarts": 1,
        "delayed_by": ["steamwebhelper.exe"],
    }


def test_a_restart_alone_is_counted():
    found = counted(events=EVENTS[1:], html=HTML_LOG)
    assert (found["webhelper_delays"], found["webhelper_restarts"]) == (0, 1)


def test_a_clean_shutdown_counts_as_the_case_and_nothing_else():
    assert counted(events=EVENTS[1:], exits=EXIT_LOG) == {
        "shutdowns_with_steam": 1,
        "webhelper_delays": 0,
        "webhelper_restarts": 0,
        "delayed_by": [],
    }


def test_a_shutdown_without_steam_is_not_the_case():
    assert counted(events=EVENTS[1:])["shutdowns_with_steam"] == 0


def test_the_helper_waiting_for_steam_is_named_but_no_web_helper_delay():
    helper = {
        "t": "2026-12-22T00:20:46",
        "id": 100,
        "message": r"Process C:\Users\x\TvShell\TvShell.exe is delaying system shutdown after",
    }
    found = counted(events=[helper, EVENTS[1]], exits=EXIT_LOG)
    assert found["delayed_by"] == ["tvshell.exe"]
    assert found["webhelper_delays"] == 0


def test_steam_restarting_or_exiting_at_another_time_does_not_count():
    html = HTML_LOG.replace("00:20:48", "00:30:48")
    exits = EXIT_LOG.replace("00:20:50", "00:19:50")
    assert counted(events=EVENTS[1:], html=html, exits=exits)["shutdowns_with_steam"] == 0


def test_two_starts_logged_for_one_shutdown_are_one():
    twice = [*EVENTS, {"t": "2026-12-22T00:20:42", "id": 1074, "message": "again"}]
    assert counted(events=twice, exits=EXIT_LOG)["shutdowns_with_steam"] == 1


def test_a_shutdown_before_since_does_not_count():
    late = datetime(2026, 12, 22, 22, 30)
    assert counted(html=HTML_LOG, exits=EXIT_LOG, since=late)["shutdowns_with_steam"] == 0


def test_the_ledger_keeps_what_the_system_log_forgot(tmp_path, capsys):
    logs, ledger = tmp_path / "logs", tmp_path / "state" / "events.json"
    logs.mkdir()
    (logs / "steamui_html.txt").write_text(HTML_LOG, encoding="utf-8")
    assert steam_shutdown.report(logs, ledger, SINCE, EVENTS) == 0
    first = capsys.readouterr().out
    assert steam_shutdown.report(logs, ledger, SINCE, []) == 0
    assert capsys.readouterr().out == first
    assert "webhelper_delays = 1" in first.splitlines()
    assert len(json.loads(ledger.read_text(encoding="utf-8"))) == 2


def test_missing_steam_logs_fail_rather_than_pass(tmp_path):
    assert steam_shutdown.report(tmp_path / "none", tmp_path / "l.json", SINCE, EVENTS) == 1


def test_the_check_bounds_what_the_script_prints():
    check = tomllib.loads((REPO / "checks" / "steam-shutdown.toml").read_text(encoding="utf-8"))
    printed = counted()
    assert set(check["measure"]) <= set(printed)
    assert check["case"] in check["measure"]
    assert check["measure"][check["case"]] == {"min": 1}
