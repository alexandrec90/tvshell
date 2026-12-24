"""Is the TV working? What the TV's programs left behind, read for problems.

The fix pass sends a fixer at what a gate says is red and nothing else, and no CI gate can
see a crash on this PC. So devkit runs `scripts/health.py` on this PC every half hour,
right after its deploy (the runtime health contract of `.claude/rules/local-e2e.md`), and
that calls `main()`: every problem since the window opened is a `FAILED <id>` line, the id
the kind and where (`finding_id`), never a time or a count, so forty of one crash are one
fixer; the evidence goes to `logs/runtime-health.json`, the artifact the fixer starts from.

What counts as a problem:

- **crash**: a TV program (`WATCHED_APPS`) in the Windows Application log's crash events,
  or a Kodi crash dump. Each one carries the lines Kodi logged just before it, from
  `kodi.log`, `kodi.old.log` and the copies the helper keeps in `crashes/` (Kodi
  overwrites its log on the next start). A Kodi crash after Kodi's own last line
  (`KODI_EXITED`) is a note in the artifact, not a crash: Kodi 21.3 corrupts its heap in
  its final teardown on most exits on this PC (0xc0000374 in ntdll), after it has saved
  everything. The defect is Kodi's, and no change here can fix it. So is a Kodi crash
  stuck on `KODI_COVERED`, playing video behind the game: Kodi 21.3 cannot present it, and
  the guard that stopped covered video is off by the owner's choice (they listen behind the
  game), so its launcher restarts Kodi and the crash is a note, the cost they accepted.
- **error**: an `ERROR` line in the helper's log. The helper logs ERROR only for a defect
  someone has to fix (`Cfg.Error` in `helper/TvShell.cs`).
- **focus**: Windows refusing most of the helper's focus changes. A refused focus is a
  controller that talks to the wrong screen, which is what the person sees.
- **helper-down**: the tray helper is not running, so nothing above is being recorded.
  Within `STARTUP_GRACE` of sign-in it is a note (`helper-starting`): Windows starts it
  from its `Run` value minutes after sign-in on a busy boot. Closed with Exit in its tray
  menu since sign-in, it is a note too (`helper-closed`): the person's choice, not a defect.
  So is one switched off in Windows' Startup apps (`helper-off`).
- **mark**: a problem the person marked on the TV (`marks/<time>/`, Minus and Plus held or
  the tray) that no fixer has resolved yet: no `resolved.txt` in its folder. The fixer
  writes that file, saying what it found and changed, once it has dealt with the mark.

The window is the last `WINDOW`, cut at `DEVKIT_HEALTH_SINCE` (when this machine installed
the code it runs now) when devkit sets it, else at the moment the installed helper was
built: a deployed fix makes what came before it history, not a finding. Marks are not cut:
a deploy is not a fix for what the person saw. On 2026-12-09 a mark at 21:35 went red, an
unrelated merge at 21:40 held its fixer for a re-test, and the deploy at 22:01 made the mark
history, so no fixer ever went. A PC that never
ran the helper (none installed, no log) is healthy: there is nothing of it to read.

    python -m tvshell.health            # check, write the artifact, exit 1 on any problem
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from tvshell import processes, startup
from tvshell.tiles import INSTALL_DIR

REPO = Path(__file__).resolve().parent.parent
ARTIFACT = REPO / "logs" / "runtime-health.json"
LOCAL = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
ROAMING = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
LOG_DIR = LOCAL / "TvShell"
KODI_DIR = ROAMING / "Kodi"

WINDOW = _dt.timedelta(hours=24)
WATCHED_APPS = ("kodi.exe", "tvshell.exe")
# Refusals at or above this count, and at least this share of all focus attempts.
FOCUS_REFUSALS = 5
FOCUS_SHARE = 1 / 3
# How much of Kodi's log before a crash is evidence.
CONTEXT_BEFORE = _dt.timedelta(seconds=90)
# Windows stamps the crash event when the fault is raised, and Kodi's other threads go on
# logging until the process is torn down: on 2026-12-11 its last line came 6.5 s after the
# event, and a 5 s cut made "lost diff" look like its last word. A log that begins after the
# crash is the restarted Kodi's, never the crashed one's, so a long tail takes nothing from it.
CONTEXT_AFTER = _dt.timedelta(seconds=60)
CONTEXT_LINES = 60
# A dump this close to a logged crash is the same crash.
SAME_CRASH = _dt.timedelta(minutes=2)

CRASH = "crash"
ERROR = "error"
FOCUS = "focus"
HELPER_DOWN = "helper-down"
MARK = "mark"
KINDS = (CRASH, ERROR, FOCUS, HELPER_DOWN, MARK)
# A mark's folder is named for when it was taken (`Marks.Take` in helper/TvShell.cs).
MARK_NAME = re.compile(r"^\d{8}-\d{6}$")
MARK_STAMP = "%Y%m%d-%H%M%S"
# The file a fixer writes in a mark's folder once it has dealt with it.
RESOLVED = "resolved.txt"
# The ERROR the helper logs for a mark: a `mark` finding, not an `error` one.
MARK_ERROR = "problem marked on the TV"
# A note, not a kind: recorded in the artifact, never a red test.
CRASH_ON_EXIT = "crash-on-exit"
# Kodi's last log line, after it has saved its settings and the EPG and unloaded everything.
# Must match `Cfg.KodiExitedLine` in helper/TvShell.cs.
KODI_EXITED = "Exiting the application..."
# A note too: Kodi 21.3 crashed playing video behind another window, stuck on this line.
CRASH_COVERED = "crash-covered"
# What Kodi logs while it cannot present a frame behind another window.
# Must match `Cfg.KodiCoveredLine` in helper/TvShell.cs.
KODI_COVERED = "OutputPicture - timeout waiting for buffer"

STAMP = "%Y-%m-%d %H:%M:%S"
LINE = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:\.\d+)?"
    r"(?: (INFO|WARN|ERROR) +(\S+\[\d+\]))? (.*)$"
)
KODI_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+ ")
# Set by devkit's runtime health job: when this machine installed the code it runs now.
SINCE_ENV = "DEVKIT_HEALTH_SINCE"
# A note, not a kind: the helper never ran on this PC, so there is nothing to check.
NOT_RUN = "not-run-here"
# A note: no helper yet, this soon after sign-in. Windows starts the `Run` value late on a
# busy boot (2 min 48 s on 2026-12-21); past this, no helper is `HELPER_DOWN`.
HELPER_STARTING = "helper-starting"
STARTUP_GRACE = _dt.timedelta(minutes=5)
# A note: no helper because the person chose Exit in its tray menu since signing in.
HELPER_CLOSED = "helper-closed"
# What the helper logs then. Must match `Helper.ExitChosen` in helper/TvShell.cs.
HELPER_EXIT = "helper closing (Exit from the tray menu)"
# A note: no helper because the owner switched it off in Windows' Startup apps.
HELPER_OFF = "helper-off"


@dataclass(frozen=True)
class Entry:
    """One line of the helper's log. Lines from before log levels existed read as INFO."""

    when: _dt.datetime
    level: str
    source: str
    message: str


@dataclass(frozen=True)
class Crash:
    when: _dt.datetime
    app: str
    module: str
    code: str
    seen_in: str


@dataclass
class Finding:
    kind: str
    when: str
    summary: str
    evidence: list[str] = field(default_factory=list)
    # Where it happened, stable across recurrences: never a time, a count or a pid.
    where: str = ""

    @property
    def id(self) -> str:
        return finding_id(self.kind, self.where)


def finding_id(kind: str, where: str) -> str:
    """A finding's `FAILED` id: the kind and where, with no whitespace in it. Pure."""
    place = re.sub(r"\s+", "-", where.strip()) or "tvshell"
    return f"health::{kind}::{place}"


def crash_place(app: str, module: str, code: str) -> str:
    """Where a crash happened: the app, the faulting module and the exception code. Pure."""
    return "/".join(x.lower() for x in (app, module or "unknown-module", code or "unknown-code"))


def error_place(source: str, message: str) -> str:
    """Where an ERROR came from: the role without its pid, and the message's shape. Pure.

    The shape is the message with its numbers taken out, so the same defect logged at
    another time, for another pid or another window handle keeps one id."""
    role = re.sub(r"\[\d+\]$", "", source) or "unknown"
    shape = re.sub(r"\d+", "#", message)
    digest = hashlib.sha1(shape.encode("utf-8"), usedforsecurity=False).hexdigest()
    return f"{role}/{digest[:10]}"


def parse_log(lines: Iterable[str]) -> list[Entry]:
    """The helper's log as entries; a line that is not an entry is skipped. Pure."""
    found = []
    for line in lines:
        m = LINE.match(line.rstrip("\r\n"))
        if m:
            when = _dt.datetime.strptime(m.group(1), STAMP)
            found.append(Entry(when, m.group(2) or "INFO", m.group(3) or "", m.group(4)))
    return found


def parse_crash_events(text: str) -> list[Crash]:
    """Crash events from `read_crash_events`' JSON, kept only for `WATCHED_APPS`. Pure."""
    if not text.strip():
        return []
    data = json.loads(text)
    rows = data if isinstance(data, list) else [data]
    found = []
    for row in rows:
        message = row.get("Message") or ""
        app = _field(r"Faulting application name: ([^,\r\n]+)", message)
        if app.lower() not in WATCHED_APPS:
            continue
        when = _dt.datetime.strptime(row["When"], "%Y-%m-%dT%H:%M:%S")
        module = _field(r"Faulting module name: ([^,\r\n]+)", message)
        code = _field(r"Exception code: (0x[0-9a-fA-F]+)", message)
        found.append(Crash(when, app, module, code, "Windows Application log"))
    return found


def _field(pattern: str, text: str) -> str:
    m = re.search(pattern, text)
    return m.group(1).strip() if m else ""


def read_crash_events(
    since: _dt.datetime, runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
) -> list[Crash]:
    """Application crash events (Application Error, id 1000) since `since`."""
    query = (
        "Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='Application Error';"
        f" Id=1000; StartTime=[datetime]'{since.strftime(STAMP)}'}} -ErrorAction SilentlyContinue"
        " | ForEach-Object { [pscustomobject]@{ When = $_.TimeCreated.ToString('yyyy-MM-ddTHH:mm:ss');"
        " Message = $_.Message } } | ConvertTo-Json -Compress"
    )
    done = runner(
        ["powershell", "-NoProfile", "-Command", query],
        capture_output=True,
        text=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return parse_crash_events(done.stdout or "")


def crash_dumps(kodi_dir: Path, since: _dt.datetime) -> list[Crash]:
    """Kodi's own crash dumps written since `since`."""
    found = []
    for dump in kodi_dir.glob("kodi_crashlog-*.dmp"):
        when = _dt.datetime.fromtimestamp(dump.stat().st_mtime).replace(microsecond=0)
        if when >= since:
            found.append(Crash(when, "kodi.exe", "", "", f"Kodi crash dump {dump.name}"))
    return found


def merge_crashes(events: Sequence[Crash], dumps: Sequence[Crash]) -> list[Crash]:
    """Every crash once: a dump beside an event for the same app is that event. Pure."""
    alone = [
        d
        for d in dumps
        if not any(
            e.app.lower() == d.app.lower() and abs(e.when - d.when) <= SAME_CRASH for e in events
        )
    ]
    return sorted([*events, *alone], key=lambda c: c.when)


def collapse(lines: Sequence[str]) -> list[str]:
    """Runs of lines that differ only in their numbers, folded into one with a count. Pure."""
    out: list[str] = []
    shape, run = None, 0
    for line in lines:
        this = re.sub(r"\d+", "#", line)
        if this == shape:
            run += 1
            continue
        if run:
            out.append(f"    (... {run} more like the line above)")
        out.append(line)
        shape, run = this, 0
    if run:
        out.append(f"    (... {run} more like the line above)")
    return out


def kodi_context(when: _dt.datetime, logs: Iterable[Path]) -> list[str]:
    """What the crashed Kodi logged from `CONTEXT_BEFORE` the crash to its end, from any log.

    Each log holds one run of Kodi; one whose first line is after the crash is a later run.
    """
    start, end = when - CONTEXT_BEFORE, when + CONTEXT_AFTER
    seen: dict[str, None] = {}
    for log in logs:
        try:
            text = log.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        stamped = [(m.group(1), line) for line in text.splitlines() if (m := KODI_LINE.match(line))]
        if stamped and _dt.datetime.strptime(stamped[0][0], STAMP) > when:
            continue
        for stamp, line in stamped:
            if start <= _dt.datetime.strptime(stamp, STAMP) <= end:
                seen.setdefault(line, None)
    return collapse(sorted(seen))[-CONTEXT_LINES:]


def kodi_logs(kodi_dir: Path, log_dir: Path) -> list[Path]:
    return [
        kodi_dir / "kodi.log",
        kodi_dir / "kodi.old.log",
        *sorted((log_dir / "crashes").glob("kodi-*.log")),
    ]


def after_shutdown(context: Sequence[str]) -> bool:
    """Whether the last thing Kodi logged before a crash was its own final line. Pure."""
    lines = [line for line in context if KODI_LINE.match(line)]
    return bool(lines) and lines[-1].rstrip().endswith(KODI_EXITED)


def while_covered(context: Sequence[str]) -> bool:
    """Whether Kodi crashed stuck on a frame it could not present behind another window. Pure."""
    lines = [line for line in context if KODI_LINE.match(line)]
    return bool(lines) and KODI_COVERED in lines[-1]


def crash_findings(
    crashes: Sequence[Crash], logs: Sequence[Path]
) -> tuple[list[Finding], list[Finding]]:
    """The crashes as findings, and as notes those Kodi had after it finished shutting down."""
    found, notes = [], []
    for c in crashes:
        detail = ", ".join(
            x for x in (c.code and f"exception {c.code}", c.module and f"in {c.module}") if x
        )
        evidence = kodi_context(c.when, logs) if c.app.lower() == "kodi.exe" else []
        when = c.when.strftime(STAMP)
        where = crash_place(c.app, c.module, c.code)
        if after_shutdown(evidence):
            summary = f"{c.app} crashed after it finished shutting down"
            summary += (f" ({detail})" if detail else "") + f", seen in the {c.seen_in}"
            notes.append(Finding(CRASH_ON_EXIT, when, summary, evidence, where))
            continue
        if while_covered(evidence):
            summary = f"{c.app} crashed playing video it could not show behind another window"
            summary += (f" ({detail})" if detail else "") + f", seen in the {c.seen_in}"
            notes.append(Finding(CRASH_COVERED, when, summary, evidence, where))
            continue
        summary = (
            f"{c.app} crashed" + (f" ({detail})" if detail else "") + f", seen in the {c.seen_in}"
        )
        found.append(Finding(CRASH, when, summary, evidence, where))
    return found, notes


def error_findings(entries: Sequence[Entry]) -> list[Finding]:
    """One finding per distinct ERROR message (numbers aside), with its count. Pure."""
    groups: dict[str, list[Entry]] = {}
    for e in entries:
        if e.level == "ERROR" and not e.message.startswith(MARK_ERROR):
            groups.setdefault(re.sub(r"\d+", "#", e.message), []).append(e)
    found = []
    for same in groups.values():
        first = same[0]
        times = (
            f" ({len(same)} times, last {same[-1].when.strftime(STAMP)})" if len(same) > 1 else ""
        )
        found.append(
            Finding(
                ERROR,
                first.when.strftime(STAMP),
                first.message[:300] + times,
                [first.message],
                error_place(first.source, first.message),
            )
        )
    return found


def focus_finding(entries: Sequence[Entry]) -> Finding | None:
    """A finding when Windows refused most focus changes the helper asked for. Pure."""
    refused = [e for e in entries if "refused" in e.message and "focus" in e.message]
    granted = [e for e in entries if re.search(r"-> (focused|focus back to)", e.message)]
    tried = len(refused) + len(granted)
    if len(refused) < FOCUS_REFUSALS or len(refused) < tried * FOCUS_SHARE:
        return None
    summary = f"Windows refused {len(refused)} of {tried} focus changes the helper asked for"
    return Finding(
        FOCUS,
        refused[-1].when.strftime(STAMP),
        summary,
        [e.message for e in refused[-20:]],
        "helper/focus-refused",
    )


def mark_finding(marks_dir: Path, now: _dt.datetime) -> Finding | None:
    """One finding for every mark of the last `WINDOW` with no `RESOLVED` file, or None.

    One finding for all of them, so a single fixer reads every open mark, newest first. A
    deploy does not cut this window, only a fixer's `RESOLVED` file closes a mark.

    Its id names the oldest open mark (`helper/marks/<stamp>`), not the marks as a class.
    devkit's fix pass counts fixers per id and escalates one left red after two: under one
    id for every mark, two fixers that each resolved their mark were read as fixers that
    left it unchanged once a third mark came (fixers-exhausted 9b7c0a3c, 2026-12-11: marks
    14:14, 16:40 and 16:42). The oldest names the problem that has waited longest, and it
    moves only when that mark is resolved: a fixer that leaves it open still counts."""
    try:
        folders = [p for p in marks_dir.iterdir() if p.is_dir() and MARK_NAME.match(p.name)]
    except OSError:
        return None
    open_marks = []
    for folder in folders:
        taken = _dt.datetime.strptime(folder.name, MARK_STAMP)
        if now - WINDOW <= taken <= now and not (folder / RESOLVED).exists():
            open_marks.append((taken, folder))
    if not open_marks:
        return None
    open_marks.sort(reverse=True)
    newest = open_marks[0]
    evidence = []
    for _, folder in open_marks:
        try:
            why = (folder / "why.txt").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            why = ""
        evidence.append(f"{folder}: {why}" if why else str(folder))
    summary = (
        f"{len(open_marks)} problem(s) marked on the TV with no fixer's {RESOLVED}, "
        f"newest {newest[1]}: start there, and write {RESOLVED} in each mark's folder "
        "saying what was found and changed"
    )
    oldest = open_marks[-1][1].name
    return Finding(MARK, newest[0].strftime(STAMP), summary, evidence, f"helper/marks/{oldest}")


def since_from_env(env: Mapping[str, str]) -> _dt.datetime | None:
    """`SINCE_ENV` as local time with no zone, the way the logs are stamped; None when it is
    absent or unreadable. Pure."""
    raw = env.get(SINCE_ENV, "").strip()
    try:
        moment = _dt.datetime.fromisoformat(raw) if raw else None
    except ValueError:
        return None
    if moment and moment.tzinfo:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment


def window_start(
    now: _dt.datetime, installed: Path, since: _dt.datetime | None = None
) -> _dt.datetime:
    """The last `WINDOW`, cut at `since` (devkit's install time) when given, else at the
    installed helper's build: what came before a fix is history."""
    start = now - WINDOW
    if since is not None:
        return max(start, since)
    try:
        built = _dt.datetime.fromtimestamp(installed.stat().st_mtime)
    except OSError:
        return start
    return max(start, built)


def ran_here(installed: Path, log_dir: Path) -> bool:
    """Whether the helper ever ran on this PC: it is installed, or it left a log."""
    return installed.exists() or any(
        (log_dir / name).exists() for name in ("tvshell.log", "tvshell.old.log")
    )


def read_entries(log_dir: Path, since: _dt.datetime) -> list[Entry]:
    lines: list[str] = []
    for name in ("tvshell.old.log", "tvshell.log"):
        try:
            lines += (log_dir / name).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
    return [e for e in parse_log(lines) if e.when >= since]


@dataclass
class Report:
    since: str
    checked: str
    findings: list[Finding]
    notes: list[Finding] = field(default_factory=list)

    def of(self, kind: str) -> list[Finding]:
        return [f for f in self.findings if f.kind == kind]


@dataclass(frozen=True)
class Places:
    """Where the TV's programs leave what `check` reads."""

    log_dir: Path = LOG_DIR
    kodi_dir: Path = KODI_DIR
    installed: Path = INSTALL_DIR / "TvShell.exe"

    @property
    def marks_dir(self) -> Path:
        """Where the helper keeps marks: beside its log, as `Marks.Take` writes them."""
        return self.log_dir / "marks"


def helper_down(
    now: _dt.datetime, signed_in: _dt.datetime | None, closed: _dt.datetime | None = None
) -> Finding:
    """No helper running: a note while Windows may not have started it yet, or when the person
    closed it since signing in (`closed`), else a finding. Pure.

    Windows runs the `Run` value a while after sign-in: on 2026-12-21 the check ran 1 min
    52 s after it and the helper started 56 s later, a red for a helper that was starting.
    With nobody signed in, or past `STARTUP_GRACE`, it is down."""
    when = now.strftime(STAMP)
    if signed_in is not None and now - signed_in < STARTUP_GRACE:
        return Finding(
            HELPER_STARTING,
            when,
            f"no TvShell tray helper yet, {int((now - signed_in).total_seconds())} s after "
            "sign-in: Windows starts it from its Run value",
        )
    if signed_in is not None and closed is not None and closed >= signed_in:
        return Finding(
            HELPER_CLOSED,
            closed.strftime(STAMP),
            "the person closed the TvShell tray helper from its menu; Windows starts it again "
            "at the next sign-in",
        )
    return Finding(HELPER_DOWN, when, "the TvShell tray helper is not running", where="helper/tray")


def closed_by_choice(entries: Sequence[Entry]) -> _dt.datetime | None:
    """When the person closed the last helper that ran, or None if that is not how it went. Pure.

    Any line from a later helper means one started after the exit, so the exit explains nothing."""
    ours = [e for e in entries if e.source.startswith("helper[")]
    if not ours:
        return None
    last = [e for e in ours if e.source == ours[-1].source]
    return next((e.when for e in reversed(last) if e.message == HELPER_EXIT), None)


def check(
    now: _dt.datetime | None = None,
    places: Places | None = None,
    events: Callable[[_dt.datetime], list[Crash]] = read_crash_events,
    helpers: Callable[[], list[int]] = processes.running_helpers,
    cut: _dt.datetime | None = None,
    signed_in: Callable[[], _dt.datetime | None] = processes.signed_in_at,
) -> Report:
    now = now or _dt.datetime.now().replace(microsecond=0)
    places = places or Places()
    log_dir, kodi_dir = places.log_dir, places.kodi_dir
    since = window_start(now, places.installed, cut)
    if not ran_here(places.installed, log_dir):
        note = Finding(NOT_RUN, now.strftime(STAMP), "TvShell was never run on this PC")
        return Report(since.strftime(STAMP), now.strftime(STAMP), [], [note])
    crashes = merge_crashes(events(since), crash_dumps(kodi_dir, since))
    entries = read_entries(log_dir, since)
    crashed, notes = crash_findings(crashes, kodi_logs(kodi_dir, log_dir))
    findings = crashed + error_findings(entries)
    focus = focus_finding(entries)
    if focus:
        findings.append(focus)
    marked = mark_finding(places.marks_dir, now)
    if marked:
        findings.append(marked)
    running = helpers()
    if not running and startup.is_off():
        off = "the TvShell tray helper is switched off in Windows' Startup apps"
        notes.append(Finding(HELPER_OFF, now.strftime(STAMP), off))
    elif not running:
        # The whole log, not the window: an exit two days ago still says why there is no helper.
        closed = closed_by_choice(read_entries(log_dir, _dt.datetime.min))
        down = helper_down(now, signed_in(), closed)
        (findings if down.kind == HELPER_DOWN else notes).append(down)
    return Report(since.strftime(STAMP), now.strftime(STAMP), findings, notes)


def write_artifact(report: Report, path: Path | None = None) -> Path:
    path = path or ARTIFACT  # read at call time, so a test's ARTIFACT is the one written
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "since": report.since,
        "checked": report.checked,
        "logs": {"helper": str(LOG_DIR / "tvshell.log"), "kodi": str(KODI_DIR / "kodi.log")},
        "findings": [{"id": f.id, **asdict(f)} for f in report.findings],
        "notes": [{"id": f.id, **asdict(f)} for f in report.notes],
    }
    path.write_text(json.dumps(body, indent=2), encoding="utf-8")
    return path


def describe(findings: Sequence[Finding], artifact: Path) -> str:
    """A failure message: each problem on a line, then where the evidence is. Pure."""
    lines = [f"{f.when} {f.summary}" for f in findings]
    return "\n".join([*lines, f"evidence: {artifact}"])


def failed_lines(findings: Sequence[Finding]) -> list[str]:
    """One `FAILED <id> - <summary>` line per id, as the health contract reads them. Pure.

    Two findings with one id (the same crash at two times) are one line: one fixer."""
    lines: dict[str, str] = {}
    for f in findings:
        lines.setdefault(f.id, f"FAILED {f.id} - {f.summary} (last at {f.when})")
    return list(lines.values())


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    report = check(cut=since_from_env(os.environ if env is None else env))
    path = write_artifact(report)
    for line in failed_lines(report.findings):
        print(line)
    for f in report.notes:
        print(f"note: {f.kind}: {f.when} {f.summary}")
    print(f"health: {len(report.findings)} problem(s) since {report.since}; details in {path}")
    return 1 if report.findings else 0


if __name__ == "__main__":
    sys.exit(main())
