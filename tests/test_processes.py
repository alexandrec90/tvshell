"""Telling the tray helper from a launcher (``tvshell/processes.py``).

``is_launcher``, ``helper_pids`` and ``running_tvshell`` are exercised in
``tests/test_deploy.py``, through the names ``deploy`` re-exports.
"""

import datetime as dt

from tvshell import deploy, processes


def test_deploy_uses_the_same_functions():
    assert deploy.is_launcher is processes.is_launcher
    assert deploy.helper_pids is processes.helper_pids
    assert deploy.running_tvshell is processes.running_tvshell
    assert deploy.LAUNCHER_ARGS is processes.LAUNCHER_ARGS


def test_mode_args():
    assert processes.mode_args('"C:\\my dir\\TvShell.exe" ') == []
    assert processes.mode_args('"C:\\my dir\\TvShell.exe" kodi tv') == ["kodi", "tv"]
    assert processes.mode_args("other.exe launch") is None
    assert processes.mode_args("") is None


def test_running_helpers_lists_only_the_helpers(monkeypatch):
    monkeypatch.setattr(
        processes,
        "running_tvshell",
        lambda: [
            {"ProcessId": 1, "CommandLine": '"C:\\t\\TvShell.exe"'},
            {"ProcessId": 2, "CommandLine": '"C:\\t\\TvShell.exe" kodi tv'},
        ],
    )
    assert processes.running_helpers() == [1]


def test_running_helpers_with_nothing_running(monkeypatch):
    monkeypatch.setattr(processes, "running_tvshell", list)
    assert processes.running_helpers() == []


def test_earliest_stamp_is_the_first_shell_started():
    text = "2026-12-21 11:05:00\r\n2026-12-21 10:59:48\r\n\r\n"
    assert processes.earliest_stamp(text) == dt.datetime(2026, 12, 21, 10, 59, 48)


def test_earliest_stamp_with_no_shell_or_unreadable_output():
    assert processes.earliest_stamp("") is None
    assert processes.earliest_stamp("Get-CimInstance : access denied") is None


def test_signed_in_at_reads_the_shell_start(monkeypatch):
    class Done:
        stdout = "2026-12-21 10:59:48\n"

    monkeypatch.setattr(processes.subprocess, "run", lambda *a, **k: Done())
    assert processes.signed_in_at() == dt.datetime(2026, 12, 21, 10, 59, 48)
