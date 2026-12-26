"""Which running ``TvShell.exe`` is the tray helper and which is a launcher.

One exe runs in several modes: with no argument it is the helper, with one it is a
launcher a Steam tile started (a show or a game in progress). The deploy stops only the
helper, and the health checks ask whether one is running.
"""

from __future__ import annotations

import datetime as _dt
import json
import subprocess

LAUNCHER_ARGS = (
    "launch",
    "launch-desk",
    "launch-tv",
    "kodi",
    "youtube",
    "tubi",
    "backwhen-app",
)


def mode_args(command_line: str) -> list[str] | None:
    """What follows TvShell.exe on a command line, or None when it is not on it. Pure."""
    parts = command_line.replace('"', " ").split()
    for i, part in enumerate(parts):
        if part.lower().endswith("tvshell.exe"):
            return parts[i + 1 :]
    return None


def is_launcher(command_line: str) -> bool:
    """Whether a TvShell.exe command line is a launcher: its mode is one a tile starts."""
    args = mode_args(command_line) or []
    return any(arg.lower() in LAUNCHER_ARGS for arg in args[:1])


def helper_pids(processes: list[dict]) -> list[int]:
    """PIDs of running helpers, from ``[{"ProcessId": .., "CommandLine": ..}]``.

    The helper is the exe with no argument at all, not merely "no launcher": the tests run
    the exe in dozens of other modes, and a deploy that took one for the helper killed it,
    failing the other deploy whose test it was (2026-12-25).
    """
    return [p["ProcessId"] for p in processes if mode_args(p.get("CommandLine") or "") == []]


def running_tvshell() -> list[dict]:
    query = (
        "Get-CimInstance Win32_Process -Filter \"Name='TvShell.exe'\" | "
        "Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"
    )
    cmd = ["powershell", "-NoProfile", "-Command", query]
    done = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603 - fixed query
    out = done.stdout.strip()
    if not out:
        return []
    data = json.loads(out)
    return data if isinstance(data, list) else [data]


def running_helpers() -> list[int]:
    """PIDs of the tray helpers running on this PC right now."""
    return helper_pids(running_tvshell())


SHELL_STAMP = "%Y-%m-%d %H:%M:%S"


def earliest_stamp(text: str) -> _dt.datetime | None:
    """The earliest `SHELL_STAMP` line in `text`, or None when it has none. Pure."""
    stamps = []
    for line in text.splitlines():
        try:
            stamps.append(_dt.datetime.strptime(line.strip(), SHELL_STAMP))
        except ValueError:
            continue
    return min(stamps, default=None)


def signed_in_at() -> _dt.datetime | None:
    """When the signed-in person's shell (explorer.exe) started, or None with nobody signed in.

    Windows starts the helper from its `Run` value some time after that, minutes on a
    busy boot (2026-12-21: 2 min 48 s)."""
    query = (
        "Get-CimInstance Win32_Process -Filter \"Name='explorer.exe'\" | "
        "ForEach-Object { $_.CreationDate.ToString('yyyy-MM-dd HH:mm:ss') }"
    )
    cmd = ["powershell", "-NoProfile", "-Command", query]
    done = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603 - fixed query
    return earliest_stamp(done.stdout or "")
