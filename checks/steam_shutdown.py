"""What the owner's shutdowns of this PC stopped on, for the `steam-shutdown` check.

A shutdown or restart starts with User32 1074 (System log) and is over for the person when
their session has ended (LocalSessionManager 23). Between the two, Windows names every program
that stood in the way:

- winsrvext 100 and 101 (System log): still running 5 s after it was told to close, which is
  when Windows shows the "this app is preventing you from shutting down" screen;
- Winsrv 10001 and 10002 (Application log): refused the shutdown, or was ended as hung.

Steam's logs say when it started and when it ended by itself (`Startup`, `Shutdown` in
`bootstrap_log.txt`), and when it started a new web helper because Windows had closed the
first (`Restart webhelper process`). The helper's log says whether it saw Steam gone before it
let Windows go on.

This PC's System log keeps only hours and the other logs are rotated, so each run adds what it
finds to a small file (`--ledger`) and counts from that: a shutdown is then counted for good,
provided one run happens within hours of the next start, which the half-hourly health run sees
to.

Prints, for `acceptance.py`:

    shutdowns_with_steam = <shutdowns since `--since` that Steam was running at>
    webhelper_delays = <shutdowns Steam's web helper was named in the way of>
    webhelper_restarts = <shutdowns in which Steam restarted its web helper>
    programs_in_the_way = <programs named in the way, summed over the shutdowns; the helper
        waiting for Steam is one only when Steam did not then close cleanly>
    steam_not_closed_first = <shutdowns with Steam that it did not leave by its own exit, seen
        by the helper before Windows went on to the other programs>
    shutdowns_unfinished = <shutdowns that never ended the session: called off, or the power cut>
    longest_shutdown_seconds = <from its start to the end of the session>
    delayed_by = <every program Windows named, for the reader; not a number to bound>

    python steam_shutdown.py report <Steam logs dir> --helper-logs <dir> --ledger <file>
        --since <local ISO time> --helper <the installed TvShell.exe>

Standard library only; the event logs are read through PowerShell's Get-WinEvent, which needs
no elevation for these.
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
from typing import NamedTuple

# Windows logs one 1074 per caller, so a second one this soon is the same shutdown. It is also
# how far a shutdown that never ended the session is looked at, and how long one may be under
# way before it counts as such.
WINDOW = timedelta(seconds=120)

WEBHELPER = "steamwebhelper.exe"
HELPER = "tvshell.exe"

# An event's provider (without Microsoft's prefix, which Windows gives some and not others:
# the delay's is plain `winsrvext`) and id, to what it says.
EVENT_KINDS = {
    ("user32", 1074): "start",
    ("terminalservices-localsessionmanager", 23): "end",
    ("winsrvext", 100): "in-the-way",
    ("winsrvext", 101): "in-the-way",
    ("winsrv", 10001): "in-the-way",
    ("winsrv", 10002): "in-the-way",
}
PROGRAM = re.compile(
    r"Process (?P<delays>.+?)(?: from package .+?)? is delaying system shutdown"
    r"|(?:veto the shutdown|because it was hung): (?P<refuses>.+?)\.?\s*$",
    re.IGNORECASE,
)

STEAM_LINE = re.compile(r"^\[(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\] (.*)$")
# Within one second Steam's updater exits and starts Steam again, never the reverse: `steam-exit`
# sorting before `steam-up` keeps the ledger, which is sorted, in that order.
STEAM_KINDS = {
    "Startup - Steam": "steam-up",
    "Shutdown": "steam-exit",
    "Restart webhelper process": "webhelper-restart",
}
# The tray helper's lines only: its tests write to the same log under the role `session-end`.
HELPER_LINE = re.compile(r"^(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\.\d+ \w+ +helper\[\d+\] (.*)$")
HELPER_KINDS = {
    "Steam closed in ": "saw-steam-gone",
    "Windows is ending the session; Steam is not running": "saw-no-steam",
}

# Get-WinEvent fails when nothing matches, so that is "no events", and the catch keeps the
# exit code for a real failure.
QUERY = (
    "try { $e = @(Get-WinEvent -ErrorAction Stop -FilterHashtable "
    "@{LogName='System';Id=1074,100,101},"
    "@{LogName='Application';ProviderName='Microsoft-Windows-Winsrv';Id=10001,10002},"
    "@{LogName='Microsoft-Windows-TerminalServices-LocalSessionManager/Operational';Id=23}) } "
    "catch [System.Exception] { if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') "
    "{ $e = @() } else { throw } }; "
    "ConvertTo-Json -Compress @($e | "
    "ForEach-Object { [pscustomobject]@{ t = $_.TimeCreated.ToString('yyyy-MM-ddTHH:mm:ss'); "
    "provider = $_.ProviderName; id = $_.Id; message = $_.Message } })"
)


class Shutdown(NamedTuple):
    """`finished` is None when the session did not end; `until` is then how far to look."""

    start: datetime
    finished: datetime | None
    until: datetime


def entry(t: str, kind: str, program: str = "") -> dict:
    return {"t": t, "kind": kind, "program": program}


def readings(events: Iterable[dict]) -> list[dict]:
    """The event logs' events as ledger entries, any other event left out. Pure."""
    found = []
    for event in events:
        provider = event["provider"].lower().removeprefix("microsoft-windows-")
        kind = EVENT_KINDS.get((provider, event["id"]))
        if kind != "in-the-way":
            if kind:
                found.append(entry(event["t"], kind))
            continue
        named = PROGRAM.search(event.get("message") or "")
        path = (named["delays"] or named["refuses"]) if named else "a program not named"
        found.append(entry(event["t"], kind, path.replace("/", "\\").rsplit("\\", 1)[-1].lower()))
    return found


def log_entries(
    lines: Iterable[str], pattern: re.Pattern[str], kinds: dict[str, str]
) -> list[dict]:
    """The lines of a log whose text starts with one of `kinds`, as ledger entries. Pure."""
    found = []
    for line in lines:
        match = pattern.match(line.strip())
        if match:
            day, time, text = match.groups()
            found += [
                entry(f"{day}T{time}", kind)
                for start, kind in kinds.items()
                if text.startswith(start)
            ]
    return found


def merge(known: Iterable[dict], new: Iterable[dict]) -> list[dict]:
    """Both lists' entries, each once, oldest first. Pure.

    An entry without a kind is from the first version of the ledger, which held only the start
    of a shutdown (no program) and the path of a program delaying it.
    """
    unique = set()
    for e in [*known, *new]:
        program = e["program"].replace("/", "\\").rsplit("\\", 1)[-1].lower()
        unique.add((e["t"], e.get("kind") or ("in-the-way" if program else "start"), program))
    return [entry(*key) for key in sorted(unique)]


def times(entries: Iterable[dict], kind: str) -> list[datetime]:
    return [datetime.fromisoformat(e["t"]) for e in entries if e["kind"] == kind]


def shutdowns(entries: list[dict], since: datetime, now: datetime) -> list[Shutdown]:
    """The shutdowns begun at or after `since`, but for one that may still be under way. Pure."""
    starts: list[datetime] = []
    for when in times(entries, "start"):
        if when >= since and (not starts or when - starts[-1] > WINDOW):
            starts.append(when)
    ends = times(entries, "end")
    found = []
    for i, start in enumerate(starts):
        following = starts[i + 1] if i + 1 < len(starts) else datetime.max
        finished = next((end for end in ends if start <= end < following), None)
        if finished or now - start > WINDOW:
            found.append(Shutdown(start, finished, finished or start + WINDOW))
    return found


def steam_was_up(entries: list[dict], start: datetime) -> bool:
    """Whether Steam's own log has it running at `start`: started, and neither ended since nor
    taken down with the session before this one. Pure."""
    last = ""
    for e in entries:
        if datetime.fromisoformat(e["t"]) >= start:
            break
        if e["kind"] in ("steam-up", "steam-exit", "end"):
            last = e["kind"]
    return last == "steam-up"


def count(entries: list[dict], since: datetime, now: datetime) -> dict[str, int | list[str]]:
    """The readings of the shutdowns in `entries` begun at or after `since`. Pure."""
    with_steam = delays = restarts = in_the_way = not_first = unfinished = longest = 0
    named: set[str] = set()
    for one in shutdowns(entries, since, now):
        during = [e for e in entries if one.start <= datetime.fromisoformat(e["t"]) <= one.until]
        kinds = {e["kind"] for e in during}
        programs = {e["program"] for e in during if e["kind"] == "in-the-way"}
        steam = (
            WEBHELPER in programs
            or not kinds.isdisjoint({"webhelper-restart", "steam-exit", "saw-steam-gone"})
            or (steam_was_up(entries, one.start) and "saw-no-steam" not in kinds)
        )
        # Steam's own word that it ended itself, and the helper's that it was gone in time.
        clean = "steam-exit" in kinds and not kinds.isdisjoint({"saw-steam-gone", "saw-no-steam"})
        named |= programs
        with_steam += steam
        delays += WEBHELPER in programs
        restarts += "webhelper-restart" in kinds
        in_the_way += len(programs - {HELPER} if clean else programs)
        not_first += steam and not clean
        unfinished += one.finished is None
        longest = max(longest, int((one.until - one.start).total_seconds()))
    return {
        "shutdowns_with_steam": with_steam,
        "webhelper_delays": delays,
        "webhelper_restarts": restarts,
        "programs_in_the_way": in_the_way,
        "steam_not_closed_first": not_first,
        "shutdowns_unfinished": unfinished,
        "longest_shutdown_seconds": longest,
        "delayed_by": sorted(named),
    }


def counted_from(since: datetime, helper: Path) -> datetime:
    """The later of `since` and the installed helper's build: a deploy writes that file only
    when the helper changed, and a shutdown under the one before says nothing of this one."""
    return max(since, datetime.fromtimestamp(helper.stat().st_mtime))


def read_events() -> list[dict]:
    cmd = ["powershell", "-NoProfile", "-Command", QUERY]
    done = subprocess.run(cmd, capture_output=True, text=True, errors="replace", check=True)
    out = done.stdout.strip()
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


def report(logs: Path, helper_logs: Path, ledger: Path, since: datetime, events: list[dict]) -> int:
    for folder in (logs, helper_logs):
        if not folder.is_dir():
            print(f"no logs at {folder}", file=sys.stderr)
            return 1
    steam = read_lines(logs, "bootstrap_log.txt", "steamui_html.previous.txt", "steamui_html.txt")
    helper = read_lines(helper_logs, "tvshell.old.log", "tvshell.log")
    entries = update_ledger(
        ledger,
        [
            *readings(events),
            *log_entries(steam, STEAM_LINE, STEAM_KINDS),
            *log_entries(helper, HELPER_LINE, HELPER_KINDS),
        ],
    )
    # Local time, as every log here writes it.
    for name, value in count(entries, since, datetime.now()).items():
        print(f"{name} = {', '.join(value) or 'nothing' if isinstance(value, list) else value}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("logs", type=Path)
    rep.add_argument("--helper-logs", type=Path, required=True)
    rep.add_argument("--ledger", type=Path, required=True)
    rep.add_argument("--since", type=datetime.fromisoformat, required=True)
    rep.add_argument("--helper", type=Path, required=True)
    args = parser.parse_args(argv)
    since = counted_from(args.since, args.helper)
    return report(args.logs, args.helper_logs, args.ledger, since, read_events())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
