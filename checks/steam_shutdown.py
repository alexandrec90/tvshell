"""Shutdowns of this PC that Steam's web helper held up, for the `steam-shutdown` check.

Windows logs the start of a shutdown or restart (System log, User32 1074) and every program
still running 5 s into it (winsrvext 100, "Process <path> is delaying system shutdown
after 5000 milliseconds."). Steam's own logs say the rest: `Restart webhelper process` when
Windows closed its web helper first and Steam started another in the middle of the shutdown,
and `Shutdown` in `bootstrap_log.txt` when Steam itself ended.

This PC's System log keeps only hours, so each run adds the events it finds to a small file
(`--ledger`) and counts from that: a shutdown is then counted for good, provided one run
happens within hours of the next start, which the half-hourly health run sees to.

Prints, for `acceptance.py`:

    shutdowns_with_steam = <shutdowns since `--since` that Steam was running at>
    webhelper_delays = <those with a winsrvext 100 naming steamwebhelper.exe>
    webhelper_restarts = <those with Steam restarting its web helper>
    delayed_by = <every program Windows named, for the reader; not a number to bound>

    python steam_shutdown.py report <Steam logs dir> --ledger <file> --since <local ISO time>

Standard library only; the System log is read through PowerShell's Get-WinEvent, which needs
no elevation for it.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

# Everything a shutdown closes is asked within its first minute; two leave room. A second
# 1074 inside it (Windows logs one per caller) is the same shutdown.
WINDOW = timedelta(seconds=120)

WEBHELPER = "steamwebhelper.exe"
DELAY = re.compile(r"Process (.+?) is delaying system shutdown", re.IGNORECASE)
STEAM_LINE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] (.*)$")
RESTART = "Restart webhelper process"

# Get-WinEvent fails when nothing matches, the usual case, so that is "no events", and the
# catch keeps the exit code for a real failure.
QUERY = (
    "try { $e = @(Get-WinEvent -FilterHashtable @{LogName='System';Id=1074,100} -ErrorAction Stop) } "
    "catch [System.Exception] { if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') "
    "{ $e = @() } else { throw } }; "
    "@($e | Where-Object { $_.ProviderName -in 'User32','Microsoft-Windows-winsrvext' } | "
    "ForEach-Object { [pscustomobject]@{ t = $_.TimeCreated.ToString('yyyy-MM-ddTHH:mm:ss'); "
    "id = $_.Id; message = $_.Message } }) | ConvertTo-Json -Compress"
)


def readings(events: Iterable[dict]) -> list[dict]:
    """The System log's events as ledger entries: `{"t", "program"}`, `program` "" for the
    start of a shutdown, else the path Windows named as delaying it. Pure."""
    found = []
    for event in events:
        if event["id"] == 1074:
            found.append({"t": event["t"], "program": ""})
            continue
        named = DELAY.search(event.get("message") or "")
        if named:
            found.append({"t": event["t"], "program": named.group(1)})
    return found


def merge(known: Iterable[dict], new: Iterable[dict]) -> list[dict]:
    """Both lists' entries, each once, oldest first. Pure."""
    unique = {(e["t"], e["program"]) for e in [*known, *new]}
    return [{"t": t, "program": program} for t, program in sorted(unique)]


def steam_times(lines: Iterable[str], text: str) -> list[datetime]:
    """When a Steam log wrote a line starting with `text`. Pure."""
    times = []
    for line in lines:
        match = STEAM_LINE.match(line.strip())
        if match and match.group(2).startswith(text):
            times.append(datetime.fromisoformat(match.group(1)))
    return times


def count(
    entries: list[dict], restarts: list[datetime], exits: list[datetime], since: datetime
) -> dict[str, int | list[str]]:
    """The readings of the shutdowns in `entries` at or after `since`. Pure.

    Steam was running at a shutdown when anything of Steam's own shows in its window: its web
    helper named or restarted, or its own `Shutdown` line.
    """
    starts: list[datetime] = []
    for entry in entries:
        when = datetime.fromisoformat(entry["t"])
        if (
            not entry["program"]
            and when >= since
            and (not starts or when - starts[-1] > WINDOW)
        ):
            starts.append(when)
    with_steam = delays = restarted = 0
    named: set[str] = set()
    for start in starts:

        def during(when: datetime, start: datetime = start) -> bool:
            return start <= when <= start + WINDOW

        programs = {
            e["program"].replace("/", "\\").rsplit("\\", 1)[-1].lower()
            for e in entries
            if e["program"] and during(datetime.fromisoformat(e["t"]))
        }
        named |= programs
        delayed = WEBHELPER in programs
        restart = any(during(t) for t in restarts)
        delays += delayed
        restarted += restart
        with_steam += delayed or restart or any(during(t) for t in exits)
    return {
        "shutdowns_with_steam": with_steam,
        "webhelper_delays": delays,
        "webhelper_restarts": restarted,
        "delayed_by": sorted(named),
    }


def read_events() -> list[dict]:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command", QUERY],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if not out:
        return []
    parsed = json.loads(out)
    return parsed if isinstance(parsed, list) else [parsed]


def read_lines(folder: Path, *names: str) -> list[str]:
    lines: list[str] = []
    for name in names:
        path = folder / name
        if path.exists():
            lines += path.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines


def update_ledger(ledger: Path, new: list[dict]) -> list[dict]:
    """The ledger with `new` added, written back only when that changed it."""
    known = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else []
    merged = merge(known, new)
    if merged != known:
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(json.dumps(merged, indent=1), encoding="utf-8")
    return merged


def report(logs: Path, ledger: Path, since: datetime, events: list[dict]) -> int:
    if not logs.is_dir():
        print(f"no Steam logs at {logs}", file=sys.stderr)
        return 1
    entries = update_ledger(ledger, readings(events))
    restarts = steam_times(
        read_lines(logs, "steamui_html.previous.txt", "steamui_html.txt"), RESTART
    )
    exits = steam_times(read_lines(logs, "bootstrap_log.txt"), "Shutdown")
    for name, value in count(entries, restarts, exits, since).items():
        print(f"{name} = {', '.join(value) or 'nothing' if isinstance(value, list) else value}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("logs", type=Path)
    rep.add_argument("--ledger", type=Path, required=True)
    rep.add_argument("--since", type=datetime.fromisoformat, required=True)
    args = parser.parse_args(argv)
    return report(args.logs, args.ledger, args.since, read_events())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
