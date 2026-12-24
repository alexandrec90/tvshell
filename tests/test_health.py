import datetime as dt
import json
import os
import subprocess

import pytest

from tvshell import health

T = dt.datetime(2026, 11, 21, 11, 35, 44)


def at(seconds: int) -> dt.datetime:
    return T + dt.timedelta(seconds=seconds)


def entry(message: str, level: str = "INFO", seconds: int = 0) -> health.Entry:
    return health.Entry(at(seconds), level, "helper[1]", message)


# --- the helper's log ---------------------------------------------------------------------


def test_parse_log_reads_levelled_and_old_lines():
    found = health.parse_log(
        [
            "2026-11-21 11:35:50.123 ERROR helper[42] Kodi crashed (exit 0xC0000005)\n",
            "2026-11-21 11:35:50.200 WARN  kodi[7] kodi rpc x failed",
            "2026-11-20 19:05:41 kodi launcher: playing channel 146",  # before levels existed
            "not a log line",
            "",
        ]
    )
    assert [(e.level, e.source, e.message) for e in found] == [
        ("ERROR", "helper[42]", "Kodi crashed (exit 0xC0000005)"),
        ("WARN", "kodi[7]", "kodi rpc x failed"),
        ("INFO", "", "kodi launcher: playing channel 146"),
    ]
    assert found[0].when == dt.datetime(2026, 11, 21, 11, 35, 50)


def test_read_entries_spans_the_rotated_log_and_cuts_at_since(tmp_path):
    (tmp_path / "tvshell.old.log").write_text("2026-11-21 09:00:00.000 INFO  helper[1] old\n")
    (tmp_path / "tvshell.log").write_text(
        "2026-11-21 10:00:00.000 INFO  helper[1] before\n2026-11-21 12:00:00.000 INFO  helper[1] new\n"
    )
    found = health.read_entries(tmp_path, dt.datetime(2026, 11, 21, 8, 0))
    assert [e.message for e in found] == ["old", "before", "new"]
    assert [e.message for e in health.read_entries(tmp_path, dt.datetime(2026, 11, 21, 11, 0))] == [
        "new"
    ]


def test_read_entries_without_logs_is_empty(tmp_path):
    assert health.read_entries(tmp_path, T) == []


def test_error_findings_group_repeats_by_shape():
    found = health.error_findings(
        [
            entry("tick error (1x so far): boom", "ERROR"),
            entry("all fine"),
            entry("tick error (2x so far): boom", "ERROR", seconds=60),
            entry("refused", "WARN"),
            entry("add-on patch X: no longer contains the code it patches", "ERROR"),
        ]
    )
    assert [f.kind for f in found] == ["error", "error"]
    assert "2 times" in found[0].summary
    assert found[1].summary.startswith("add-on patch X")


def test_focus_finding_needs_many_refusals_and_a_large_share():
    refused = [entry("controller press -> Windows refused to focus game", "WARN")] * 5
    granted = [entry("controller press -> focused game")]
    found = health.focus_finding(refused + granted)
    assert found is not None and found.kind == "focus"
    assert "5 of 6" in found.summary
    # a few refusals is ordinary; many among very many successes is too
    assert health.focus_finding(refused[:4]) is None
    assert health.focus_finding(refused + granted * 20) is None


def test_a_granted_press_still_counts_when_it_names_where_focus_was():
    refused = [entry("controller press -> Windows refused to focus game", "WARN")] * 5
    granted = [
        entry(
            "controller press -> focused game (focus was with chrome[1] on desk at {X=0,Y=0,Width=1920,Height=1200})"
        )
    ] * 20
    assert health.focus_finding(refused + granted) is None


def test_focus_finding_counts_the_keyboard_too():
    keys = [entry("keyboard on desk -> Windows refused the focus change", "WARN")] * 5
    back = [entry("keyboard on desk -> focus back to the desk")] * 11
    assert health.focus_finding(keys + back) is None
    assert health.focus_finding(keys + back[:5]) is not None


# --- crashes ------------------------------------------------------------------------------

KODI_EVENT = (
    "Faulting application name: kodi.exe, version: 21.3.0.0, time stamp: 0x6922eafc\r\n"
    "Faulting module name: VCRUNTIME140.dll, version: 14.44.35211.0\r\n"
    "Exception code: 0xc0000005\r\n"
)


def test_parse_crash_events_keeps_watched_apps_only():
    text = json.dumps(
        [
            {"When": "2026-11-21T11:35:45", "Message": KODI_EVENT},
            {"When": "2026-11-21T11:00:00", "Message": "Faulting application name: other.exe, x"},
        ]
    )
    assert health.parse_crash_events(text) == [
        health.Crash(
            dt.datetime(2026, 11, 21, 11, 35, 45),
            "kodi.exe",
            "VCRUNTIME140.dll",
            "0xc0000005",
            "Windows Application log",
        )
    ]


def test_parse_crash_events_single_object_and_empty():
    # PowerShell unwraps a single result, and prints nothing for none
    one = json.dumps({"When": "2026-11-21T11:35:45", "Message": KODI_EVENT})
    assert len(health.parse_crash_events(one)) == 1
    assert health.parse_crash_events("") == []


def test_read_crash_events_asks_for_the_window(monkeypatch):
    seen = {}

    def run(argv, **kwargs):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    assert health.read_crash_events(T, runner=run) == []
    assert "StartTime=[datetime]'2026-11-21 11:35:44'" in seen["argv"][-1]


def test_crash_dumps_since(tmp_path):
    old, new = tmp_path / "kodi_crashlog-a.dmp", tmp_path / "kodi_crashlog-b.dmp"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    os.utime(old, (at(-7200).timestamp(),) * 2)
    os.utime(new, (T.timestamp(),) * 2)
    found = health.crash_dumps(tmp_path, at(-60))
    assert [c.seen_in for c in found] == ["Kodi crash dump kodi_crashlog-b.dmp"]


def test_merge_crashes_drops_a_dump_beside_its_event():
    event = health.Crash(T, "kodi.exe", "m", "0xc0000005", "log")
    same = health.Crash(at(30), "kodi.exe", "", "", "dump")
    other = health.Crash(at(3600), "kodi.exe", "", "", "dump")
    assert health.merge_crashes([event], [same, other]) == [event, other]


def test_collapse_folds_runs_that_differ_in_numbers():
    lines = ["sync error: 5006.1", "sync error: 5007.2", "sync error: 5008.3", "other", "x 1"]
    assert health.collapse(lines) == [
        "sync error: 5006.1",
        "    (... 2 more like the line above)",
        "other",
        "x 1",
    ]
    assert health.collapse(["a 1", "a 2"]) == ["a 1", "    (... 1 more like the line above)"]


def test_kodi_context_takes_the_lines_before_the_crash_from_any_copy(tmp_path):
    log, copy = tmp_path / "kodi.log", tmp_path / "kodi-copy.log"
    log.write_text(
        "2026-11-21 11:30:00.000 T:1 info <general>: long before\n"
        "2026-11-21 11:35:23.700 T:2 info <general>: Opening stream: 50001 source: 256\n"
        "                                                   \n"
        "2026-11-21 11:35:44.698 T:3 warning <general>: timeout waiting for buffer\n"
    )
    copy.write_text("2026-11-21 11:35:44.698 T:3 warning <general>: timeout waiting for buffer\n")
    found = health.kodi_context(T, [log, copy, tmp_path / "missing.log"])
    assert found == [
        "2026-11-21 11:35:23.700 T:2 info <general>: Opening stream: 50001 source: 256",
        "2026-11-21 11:35:44.698 T:3 warning <general>: timeout waiting for buffer",
    ]


def test_kodi_logs_lists_both_logs_then_the_saved_crash_copies(tmp_path):
    kodi_dir, log_dir = tmp_path / "kodi", tmp_path / "tvshell"
    (log_dir / "crashes").mkdir(parents=True)
    for name in ("kodi-2026-11-21b.log", "kodi-2026-11-20.log", "other.log"):
        (log_dir / "crashes" / name).write_text("")
    assert health.kodi_logs(kodi_dir, log_dir) == [
        kodi_dir / "kodi.log",
        kodi_dir / "kodi.old.log",
        log_dir / "crashes" / "kodi-2026-11-20.log",
        log_dir / "crashes" / "kodi-2026-11-21b.log",
    ]
    assert health.kodi_logs(kodi_dir, tmp_path / "none") == [
        kodi_dir / "kodi.log",
        kodi_dir / "kodi.old.log",
    ]


def test_crash_findings_attach_kodi_context_only_to_kodi(tmp_path):
    log = tmp_path / "kodi.log"
    log.write_text("2026-11-21 11:35:40.000 T:1 info <general>: just before\n")
    crashes = [
        health.Crash(T, "kodi.exe", "VCRUNTIME140.dll", "0xc0000005", "Windows Application log"),
        health.Crash(T, "TvShell.exe", "", "", "Windows Application log"),
    ]
    (kodi, helper), _ = health.crash_findings(crashes, [log])
    assert kodi.summary == (
        "kodi.exe crashed (exception 0xc0000005, in VCRUNTIME140.dll), seen in the Windows Application log"
    )
    assert kodi.evidence == ["2026-11-21 11:35:40.000 T:1 info <general>: just before"]
    assert helper.summary == "TvShell.exe crashed, seen in the Windows Application log"
    assert helper.evidence == []


# --- the window and the whole check -------------------------------------------------------


def test_window_start_cuts_at_the_installed_build(tmp_path):
    exe = tmp_path / "TvShell.exe"
    assert health.window_start(T, exe) == T - health.WINDOW  # nothing installed
    exe.write_bytes(b"x")
    os.utime(exe, (at(-3600).timestamp(),) * 2)
    assert health.window_start(T, exe) == at(-3600)
    os.utime(exe, (at(-90000).timestamp(),) * 2)
    assert health.window_start(T, exe) == T - health.WINDOW


def make_check(
    tmp_path,
    log: str = "",
    crashes=(),
    helpers=(1,),
    kodi_log: str = "",
    kodi_old: str = "",
    signed_in=None,
):
    log_dir, kodi_dir = tmp_path / "TvShell", tmp_path / "Kodi"
    log_dir.mkdir()
    kodi_dir.mkdir()
    (log_dir / "tvshell.log").write_text(log)
    (kodi_dir / "kodi.log").write_text(kodi_log, encoding="utf-8")
    (kodi_dir / "kodi.old.log").write_text(kodi_old, encoding="utf-8")
    return health.check(
        now=T,
        places=health.Places(log_dir, kodi_dir, tmp_path / "none.exe"),
        events=lambda since: list(crashes),
        helpers=lambda: list(helpers),
        signed_in=lambda: signed_in,
    )


@pytest.fixture(autouse=True)
def startup_switch(monkeypatch):
    """The helper's entry in Windows' Startup apps, on: never this PC's own registry."""
    monkeypatch.setattr(health.startup, "is_off", lambda: False)


def test_helper_switched_off_in_startup_apps_is_a_note(tmp_path, monkeypatch):
    # The owner turned it off to free memory (2026-12-24); long after sign-in, no fixer.
    monkeypatch.setattr(health.startup, "is_off", lambda: True)
    late = T - health.STARTUP_GRACE - dt.timedelta(hours=1)
    report = make_check(tmp_path, helpers=(), signed_in=late)
    assert report.findings == []
    assert [n.kind for n in report.notes] == ["helper-off"]


def test_a_running_helper_says_nothing_of_the_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(health.startup, "is_off", lambda: True)
    report = make_check(tmp_path)
    assert (report.findings, report.notes) == ([], [])


def test_helper_not_yet_started_after_sign_in_is_a_note(tmp_path):
    # 2026-12-21: signed in 10:59:48, the check at 11:01:40 found no helper, and Windows
    # started it from the Run value at 11:02:36. Starting, not down.
    report = make_check(tmp_path, helpers=(), signed_in=T - dt.timedelta(seconds=112))
    assert report.findings == []
    assert [n.kind for n in report.notes] == ["helper-starting"]


def test_helper_down_long_after_sign_in_is_a_finding(tmp_path):
    late = T - health.STARTUP_GRACE - dt.timedelta(seconds=1)
    report = make_check(tmp_path, helpers=(), signed_in=late)
    assert [f.kind for f in report.findings] == ["helper-down"]
    assert report.notes == []


def test_helper_down_at_the_grace_edge():
    edge = health.helper_down(T, T - health.STARTUP_GRACE)
    assert (edge.kind, edge.id) == ("helper-down", "health::helper-down::helper/tray")
    early = health.helper_down(T, T - dt.timedelta(seconds=112))
    assert early.kind == "helper-starting"
    assert "112 s after sign-in" in early.summary


def test_helper_down_with_nobody_signed_in_is_a_finding(tmp_path):
    report = make_check(tmp_path, helpers=(), signed_in=None)
    assert [f.kind for f in report.findings] == ["helper-down"]


# 2026-12-23: Exit chosen in the tray menu at 18:03, and the check red from then on.
CLOSED = (
    "2026-11-19 11:23:46.183 INFO  helper[12520] helper started: TvShell.exe\n"
    "2026-11-19 18:03:05.683 INFO  helper[12520] helper closing (Exit from the tray menu)\n"
    "2026-11-19 18:03:05.705 INFO  helper[12520] helper exited\n"
    "2026-11-19 18:30:11.620 INFO  desk-blank[20604] tv.cfg: TV monitor\n"
)
SIGNED_IN = dt.datetime(2026, 11, 19, 11, 20)


def test_helper_the_person_closed_is_a_note(tmp_path):
    # Closed more than `WINDOW` ago: still closed by choice, however old the line.
    report = make_check(tmp_path, CLOSED, helpers=(), signed_in=SIGNED_IN)
    assert report.findings == []
    assert [(n.kind, n.when) for n in report.notes] == [("helper-closed", "2026-11-19 18:03:05")]


def test_helper_closed_before_this_sign_in_is_down(tmp_path):
    # Windows should have started it again at sign-in.
    signed_in = dt.datetime(2026, 11, 20, 9, 0)
    report = make_check(tmp_path, CLOSED, helpers=(), signed_in=signed_in)
    assert [f.kind for f in report.findings] == ["helper-down"]


def test_helper_started_again_after_an_exit_and_gone_is_down(tmp_path):
    log = CLOSED + "2026-11-19 19:00:00.000 INFO  helper[77] priority Normal -> AboveNormal\n"
    report = make_check(tmp_path, log, helpers=(), signed_in=SIGNED_IN)
    assert [f.kind for f in report.findings] == ["helper-down"]


def test_helper_closed_by_something_else_is_down(tmp_path):
    log = CLOSED.replace("Exit from the tray menu", "not from the tray menu: UserClosing")
    report = make_check(tmp_path, log, helpers=(), signed_in=SIGNED_IN)
    assert [f.kind for f in report.findings] == ["helper-down"]


def test_closed_by_choice_without_a_helper_line_is_none():
    assert health.closed_by_choice([]) is None
    assert health.closed_by_choice([health.Entry(T, "INFO", "kodi[7]", "x")]) is None


def test_check_healthy(tmp_path):
    report = make_check(tmp_path, "2026-11-21 11:00:00.000 INFO  helper[1] helper started\n")
    assert report.findings == []
    assert report.since == "2026-11-20 11:35:44"


def test_check_finds_each_kind(tmp_path):
    log = "2026-11-21 11:35:50.000 ERROR helper[1] Kodi crashed (exit 0xC0000005)\n"
    crash = health.Crash(T, "kodi.exe", "", "", "Windows Application log")
    report = make_check(tmp_path, log, crashes=[crash], helpers=())
    assert [f.kind for f in report.findings] == ["crash", "error", "helper-down"]
    assert report.of("crash")[0].when == "2026-11-21 11:35:44"


SHUTDOWN = (
    "2026-11-21 11:35:40.000 T:1 info <general>: Stopping the application...\n"
    "2026-11-21 11:35:43.900 T:1 info <general>: unload sections\n"
    "2026-11-21 11:35:44.157 T:1 info <general>: Exiting the application...\n"
)


def test_after_shutdown_reads_kodis_last_line():
    lines = SHUTDOWN.splitlines()
    assert health.after_shutdown(lines)
    assert health.after_shutdown([*lines, "    (... 1 more like the line above)"])
    # Kodi went on after a line like it, or never got there
    assert not health.after_shutdown([*lines, "2026-11-21 11:35:44.200 T:1 info <general>: x"])
    assert not health.after_shutdown(lines[:2])
    assert not health.after_shutdown([])


def test_the_helper_reads_the_same_last_line():
    source = (health.REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    assert f'KodiExitedLine = "{health.KODI_EXITED}";' in source


def test_check_notes_a_kodi_crash_after_it_finished_shutting_down(tmp_path):
    # Kodi 21.3 corrupts its heap in its last teardown on this PC: settings and EPG are saved
    # by then, the fault is Kodi's, and nothing here can fix it. Recorded, but not red.
    crash = health.Crash(T, "kodi.exe", "ntdll.dll", "0xc0000374", "Windows Application log")
    report = make_check(tmp_path, crashes=[crash], kodi_log=SHUTDOWN)
    assert report.findings == []
    (note,) = report.notes
    assert note.kind == "crash-on-exit"
    assert note.summary.startswith("kodi.exe crashed after it finished shutting down")
    assert note.evidence[-1].endswith("Exiting the application...")


COVERED = (
    "2026-11-21 11:35:30.000 T:2 info <general>: Opening stream: 82001 source: 256\n"
    "2026-11-21 11:35:38.019 T:3 warning <general>: CVideoPlayerVideo::OutputPicture"
    " - timeout waiting for buffer\n"
    "2026-11-21 11:35:38.127 T:3 info <general>: CDVDVideoCodecFFmpeg::CDropControl: lost diff\n"
    "2026-11-21 11:35:43.231 T:3 warning <general>: CVideoPlayerVideo::OutputPicture"
    " - timeout waiting for buffer\n"
)


def test_while_covered_reads_kodis_last_line():
    lines = COVERED.splitlines()
    assert health.while_covered(lines)
    assert health.while_covered([*lines, "    (... 1 more like the line above)"])
    # Kodi presented a frame again, or never stalled
    assert not health.while_covered(lines[:3])
    assert not health.while_covered(SHUTDOWN.splitlines())
    assert not health.while_covered([])


def test_the_helper_reads_the_same_covered_line():
    source = (health.REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    assert f'KodiCoveredLine = "{health.KODI_COVERED}";' in source


def test_check_notes_a_kodi_crash_playing_video_behind_the_game(tmp_path):
    # 2026-12-09 14:52: Kodi crashed in VCRUNTIME140 stuck on "OutputPicture - timeout waiting
    # for buffer" while the game covered it. Kodi 21.3's fault, and the guard that would stop
    # covered video is off by the owner's choice: recorded, restarted, not red.
    crash = health.Crash(T, "kodi.exe", "VCRUNTIME140.dll", "0xc0000005", "Windows Application log")
    report = make_check(tmp_path, crashes=[crash], kodi_log=COVERED)
    assert report.findings == []
    (note,) = report.notes
    assert note.kind == "crash-covered"
    assert note.summary.startswith("kodi.exe crashed playing video it could not show")
    assert note.evidence[-1].endswith("OutputPicture - timeout waiting for buffer")


LATE_COVERED = (
    "2026-11-21 11:35:39.690 T:3 warning <general>: CVideoPlayerVideo::OutputPicture"
    " - timeout waiting for buffer\n"
    "2026-11-21 11:35:39.982 T:3 info <general>: CDVDVideoCodecFFmpeg::CDropControl: lost diff\n"
    "2026-11-21 11:35:50.529 T:3 warning <general>: CVideoPlayerVideo::OutputPicture"
    " - timeout waiting for buffer\n"
)
RESTARTED = (
    "\N{ZERO WIDTH NO-BREAK SPACE}2026-11-21 11:35:56.901 T:9 info <general>: ------------\n"
    "2026-11-21 11:35:56.902 T:9 info <general>: Starting Kodi (21.3 (21.3.0)).\n"
)


def test_check_notes_a_covered_crash_whose_last_line_came_after_the_event(tmp_path):
    # 2026-12-11 12:18: Windows logged the crash at 12:18:42, Kodi's last line (stuck on the
    # covered frame) came at 12:18:48.5, and the 5 s cut ended the evidence on "lost diff":
    # the covered crash the owner accepts went red. The restarted Kodi's new log is not its.
    crash = health.Crash(T, "kodi.exe", "VCRUNTIME140.dll", "0xc0000005", "Windows Application log")
    report = make_check(tmp_path, crashes=[crash], kodi_log=RESTARTED, kodi_old=LATE_COVERED)
    assert report.findings == []
    (note,) = report.notes
    assert note.kind == "crash-covered"
    assert note.evidence[-1] == LATE_COVERED.splitlines()[-1]


def test_kodi_context_skips_a_log_that_began_after_the_crash(tmp_path):
    old, new = tmp_path / "kodi.old.log", tmp_path / "kodi.log"
    old.write_text(LATE_COVERED)
    new.write_text(RESTARTED, encoding="utf-8")
    assert health.kodi_context(T, [new, old]) == LATE_COVERED.splitlines()
    # a log that began before the crash is the crashed run's, its first line included
    assert health.kodi_context(at(15), [new])[0].startswith("2026-11-21 11:35:56.901")


def test_check_still_finds_a_kodi_crash_while_it_runs(tmp_path):
    playing = "2026-11-21 11:35:43.000 T:3 info <general>: Opening stream: 82001 source: 256\n"
    crash = health.Crash(T, "kodi.exe", "VCRUNTIME140.dll", "0xc0000005", "Windows Application log")
    report = make_check(tmp_path, crashes=[crash], kodi_log=playing)
    assert [f.kind for f in report.findings] == ["crash"]
    assert report.notes == []


def test_crash_findings_never_note_a_helper_crash(tmp_path):
    log = tmp_path / "kodi.log"
    log.write_text(SHUTDOWN)
    found, notes = health.crash_findings([health.Crash(T, "TvShell.exe", "", "", "x")], [log])
    assert [f.kind for f in found] == ["crash"]
    assert notes == []


def test_write_artifact_and_describe(tmp_path):
    report = health.Report("a", "b", [health.Finding("crash", "t", "kodi.exe crashed", ["line"])])
    report.notes.append(health.Finding("crash-on-exit", "t", "kodi.exe crashed after", []))
    path = health.write_artifact(report, tmp_path / "logs" / "runtime-health.json")
    body = json.loads(path.read_text())
    assert body["findings"] == [
        {
            "id": "health::crash::tvshell",
            "kind": "crash",
            "when": "t",
            "summary": "kodi.exe crashed",
            "evidence": ["line"],
            "where": "",
        }
    ]
    assert body["notes"] == [
        {
            "id": "health::crash-on-exit::tvshell",
            "kind": "crash-on-exit",
            "when": "t",
            "summary": "kodi.exe crashed after",
            "evidence": [],
            "where": "",
        }
    ]
    assert health.describe(report.findings, path) == f"t kodi.exe crashed\nevidence: {path}"


def test_main_exit_code_follows_findings(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(health, "ARTIFACT", tmp_path / "h.json")
    monkeypatch.setattr(health, "check", lambda cut=None: health.Report("a", "b", []))
    assert health.main([], env={}) == 0
    noted = health.Report("a", "b", [], [health.Finding("crash-on-exit", "t", "after")])
    monkeypatch.setattr(health, "check", lambda cut=None: noted)
    assert health.main([], env={}) == 0
    out = capsys.readouterr().out
    assert "note: crash-on-exit: t after" in out
    assert "FAILED" not in out
    boom = health.Finding("error", "t", "boom", where="helper/abc")
    monkeypatch.setattr(health, "check", lambda cut=None: health.Report("a", "b", [boom]))
    assert health.main([], env={}) == 1
    assert "FAILED health::error::helper/abc - boom (last at t)" in capsys.readouterr().out


def test_main_cuts_the_window_at_devkit_health_since(monkeypatch, tmp_path):
    monkeypatch.setattr(health, "ARTIFACT", tmp_path / "h.json")
    seen = []
    monkeypatch.setattr(
        health, "check", lambda cut=None: seen.append(cut) or health.Report("a", "b", [])
    )
    health.main([], env={"DEVKIT_HEALTH_SINCE": "2026-11-21T10:00:00"})
    health.main([], env={})
    assert seen == [dt.datetime(2026, 11, 21, 10, 0), None]


# --- ids: the kind and where, stable across recurrences -----------------------------------


def test_finding_id_has_no_whitespace_and_a_default_place():
    assert health.finding_id("crash", "kodi.exe/a b/0x1") == "health::crash::kodi.exe/a-b/0x1"
    assert health.finding_id("focus", "") == "health::focus::tvshell"


def test_crash_place_names_app_module_and_code_never_a_time():
    assert health.crash_place("Kodi.exe", "VCRUNTIME140.dll", "0xC0000005") == (
        "kodi.exe/vcruntime140.dll/0xc0000005"
    )
    # a dump carries neither, and its file name holds a time: that never reaches the id
    assert health.crash_place("kodi.exe", "", "") == "kodi.exe/unknown-module/unknown-code"


def test_error_place_ignores_the_pid_and_numbers_in_the_message():
    a = health.error_place("helper[123]", "Kodi crashed (exit 0xC0000005) at 11:35")
    b = health.error_place("helper[9]", "Kodi crashed (exit 0xC0000006) at 12:01")
    c = health.error_place("helper[9]", "something else broke")
    d = health.error_place("kodi-launcher[9]", "Kodi crashed (exit 0xC0000005) at 11:35")
    assert a == b
    assert a.startswith("helper/")
    assert len({a, c, d}) == 3
    assert health.error_place("", "x").startswith("unknown/")


def test_every_kind_of_finding_has_a_stable_id(tmp_path):
    log = (
        "2026-11-21 11:35:50.000 ERROR helper[1] Kodi crashed (exit 0xC0000005)\n"
        "2026-11-21 11:35:51.000 ERROR helper[2] Kodi crashed (exit 0xC0000005)\n"
    )
    crash = health.Crash(T, "kodi.exe", "x.dll", "0xc0000005", "Windows Application log")
    report = make_check(tmp_path, log, crashes=[crash], helpers=())
    ids = [f.id for f in report.findings]
    assert ids[0] == "health::crash::kodi.exe/x.dll/0xc0000005"
    assert ids[1].startswith("health::error::helper/")
    assert ids[2] == "health::helper-down::helper/tray"
    refused = [entry("focus refused", seconds=i) for i in range(6)]
    assert health.focus_finding(refused).id == "health::focus::helper/focus-refused"


def test_failed_lines_one_per_id():
    one = health.Finding("crash", "t1", "kodi.exe crashed", where="kodi.exe/x/0x1")
    again = health.Finding("crash", "t2", "kodi.exe crashed", where="kodi.exe/x/0x1")
    other = health.Finding("helper-down", "t3", "down", where="helper/tray")
    assert health.failed_lines([one, again, other]) == [
        "FAILED health::crash::kodi.exe/x/0x1 - kodi.exe crashed (last at t1)",
        "FAILED health::helper-down::helper/tray - down (last at t3)",
    ]


# --- the window ---------------------------------------------------------------------------


def test_since_from_env():
    assert health.since_from_env({}) is None
    assert health.since_from_env({"DEVKIT_HEALTH_SINCE": ""}) is None
    assert health.since_from_env({"DEVKIT_HEALTH_SINCE": "not a time"}) is None
    assert health.since_from_env({"DEVKIT_HEALTH_SINCE": "2026-11-21T10:00:00"}) == dt.datetime(
        2026, 11, 21, 10, 0
    )
    zoned = dt.datetime(2026, 11, 21, 15, 0, tzinfo=dt.timezone.utc)
    got = health.since_from_env({"DEVKIT_HEALTH_SINCE": zoned.isoformat()})
    assert got is not None
    assert got.tzinfo is None
    assert got == zoned.astimezone().replace(tzinfo=None)


def test_window_start_prefers_devkit_since_over_the_build(tmp_path):
    exe = tmp_path / "TvShell.exe"
    exe.write_bytes(b"x")
    os.utime(exe, (at(-3600).timestamp(),) * 2)
    assert health.window_start(T, exe, at(-60)) == at(-60)
    assert health.window_start(T, exe, at(-7200)) == at(-7200)  # before the build: still since
    assert health.window_start(T, exe, at(-90000)) == T - health.WINDOW


def test_check_cuts_at_the_given_since(tmp_path):
    log = "2026-11-21 11:00:00.000 ERROR helper[1] old defect\n"
    log_dir, kodi_dir = tmp_path / "TvShell", tmp_path / "Kodi"
    log_dir.mkdir()
    kodi_dir.mkdir()
    (log_dir / "tvshell.log").write_text(log)

    def run(cut):
        return health.check(
            now=T,
            places=health.Places(log_dir, kodi_dir, tmp_path / "none.exe"),
            events=lambda since: [],
            helpers=lambda: [1],
            cut=cut,
        )

    assert [f.kind for f in run(None).findings] == ["error"]
    later = run(dt.datetime(2026, 11, 21, 11, 30))
    assert later.findings == []
    assert later.since == "2026-11-21 11:30:00"


def test_check_is_healthy_on_a_pc_that_never_ran_the_helper(tmp_path):
    crash = health.Crash(T, "kodi.exe", "", "", "Windows Application log")
    report = health.check(
        now=T,
        places=health.Places(tmp_path / "TvShell", tmp_path / "Kodi", tmp_path / "TvShell.exe"),
        events=lambda since: [crash],
        helpers=lambda: [],
    )
    assert report.findings == []
    assert [n.kind for n in report.notes] == ["not-run-here"]


def test_ran_here(tmp_path):
    exe, logs = tmp_path / "TvShell.exe", tmp_path / "TvShell"
    assert not health.ran_here(exe, logs)
    logs.mkdir()
    (logs / "tvshell.old.log").write_text("")
    assert health.ran_here(exe, logs)
    exe.write_bytes(b"x")
    assert health.ran_here(exe, tmp_path / "nowhere")


# --- marks --------------------------------------------------------------------------------


def make_mark(log_dir, taken: dt.datetime, why: str = "Minus and Plus held", resolved=False):
    folder = log_dir / "marks" / taken.strftime(health.MARK_STAMP)
    folder.mkdir(parents=True)
    (folder / "why.txt").write_text(f"{taken} {why}\n")
    if resolved:
        (folder / health.RESOLVED).write_text("fixed in #87")
    return folder


def test_mark_finding_lists_open_marks_newest_first(tmp_path):
    older = make_mark(tmp_path, at(-3600))
    newer = make_mark(tmp_path, at(-60), "Mark a problem on the TV now (tray)")
    make_mark(tmp_path, at(-120), resolved=True)
    make_mark(tmp_path, at(-90000))  # older than the window
    (tmp_path / "marks" / "not-a-mark").mkdir()
    found = health.mark_finding(tmp_path / "marks", T)
    assert found is not None
    assert found.id == f"health::mark::helper/marks/{older.name}"
    assert found.when == at(-60).strftime(health.STAMP)
    assert str(newer) in found.summary and "2 problem(s)" in found.summary
    assert found.evidence[0].startswith(str(newer)) and "(tray)" in found.evidence[0]
    assert found.evidence[1].startswith(str(older))


def test_a_new_mark_after_a_resolved_one_is_a_new_problem_not_the_same_one(tmp_path):
    # Regression (2026-12-11, devkit ledger 9b7c0a3c): every mark shared one id, so devkit's
    # fix pass counted the fixer that resolved the 14:14 mark against the 16:40 and 16:42 ones
    # and escalated them as "2 fixer session(s) left it red and unchanged".
    first = make_mark(tmp_path, at(-7200))
    before = health.mark_finding(tmp_path / "marks", T)
    (first / health.RESOLVED).write_text("fixed in #103")
    make_mark(tmp_path, at(-120))
    after = health.mark_finding(tmp_path / "marks", T)
    assert before is not None and after is not None
    assert before.id != after.id


def test_a_mark_left_open_keeps_its_id_when_a_newer_one_comes(tmp_path):
    # The id moves only when its mark is resolved: a fixer that leaves the oldest open still
    # reads to the pass as the same problem, so the escalation still holds where it should.
    make_mark(tmp_path, at(-7200))
    before = health.mark_finding(tmp_path / "marks", T)
    make_mark(tmp_path, at(-120))
    after = health.mark_finding(tmp_path / "marks", T)
    assert before is not None and after is not None
    assert before.id == after.id


def test_mark_finding_none_when_every_mark_is_resolved_or_there_are_none(tmp_path):
    assert health.mark_finding(tmp_path / "marks", T) is None
    make_mark(tmp_path, at(-60), resolved=True)
    assert health.mark_finding(tmp_path / "marks", T) is None


def test_a_mark_survives_a_deploy_and_is_one_finding_not_an_error_too(tmp_path):
    # Regression (2026-12-09): a mark at 21:35 went red, an unrelated merge held its fixer for a
    # re-test, and the deploy at 22:01 cut the window past the mark: no fixer ever went.
    log = (
        "2026-11-21 11:30:00.000 ERROR helper[1] problem marked on the TV (Minus and Plus held"
        " on the controller): the screenshots and the last of the trace and logs are in x\n"
    )
    log_dir, kodi_dir = tmp_path / "TvShell", tmp_path / "Kodi"
    log_dir.mkdir()
    kodi_dir.mkdir()
    (log_dir / "tvshell.log").write_text(log)
    make_mark(log_dir, dt.datetime(2026, 11, 21, 11, 30))
    report = health.check(
        now=T,
        places=health.Places(log_dir, kodi_dir, tmp_path / "none.exe"),
        events=lambda since: [],
        helpers=lambda: [1],
        cut=dt.datetime(2026, 11, 21, 11, 33),  # deployed after the mark
    )
    assert [f.kind for f in report.findings] == ["mark"]
