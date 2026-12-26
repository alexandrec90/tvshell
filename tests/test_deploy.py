import datetime as dt
import re
import sqlite3
import subprocess
import sys
import types
from contextlib import closing
from pathlib import Path

import pytest

from tvshell import deploy, verify


@pytest.mark.parametrize(
    ("command_line", "launcher"),
    [
        ('"C:\\Users\\u\\TvShell\\TvShell.exe"', False),
        ('"C:\\Users\\u\\TvShell\\TvShell.exe" ', False),
        ('"C:\\Users\\u\\TvShell\\TvShell.exe" launch', True),
        ('"C:\\Users\\u\\TvShell\\TvShell.exe" kodi tv', True),
        ('"C:\\Users\\u\\TvShell\\TvShell.exe"  youtube', True),
        ('"C:\\Users\\u\\TvShell\\TvShell.exe" backwhen-app', True),
        ('"C:\\Users\\u\\TvShell\\TvShell.exe" --unknown', False),
        ("something.exe launch", False),
    ],
)
def test_is_launcher(command_line, launcher):
    assert deploy.is_launcher(command_line) is launcher


def test_helper_pids_keeps_only_helpers():
    processes = [
        {"ProcessId": 1, "CommandLine": '"C:\\t\\TvShell.exe"'},
        {"ProcessId": 2, "CommandLine": '"C:\\t\\TvShell.exe" kodi radio'},
        {"ProcessId": 3, "CommandLine": None},  # access denied: never kill blind
        # Another deploy's test at work: killed as a helper, it failed that deploy (2026-12-25).
        {"ProcessId": 4, "CommandLine": "C:\\tmp\\tvshell0\\TvShell.exe desk-video area 1,1,4,3"},
        {"ProcessId": 5, "CommandLine": "C:\\my dir\\TvShell.exe"},
    ]
    assert deploy.helper_pids(processes) == [1, 5]


def test_main_records_what_it_installed_though_another_deploy_replaces_it(monkeypatch, tmp_path):
    fake = FakeDeploy(monkeypatch, tmp_path)
    assert not deploy.was_installed()

    def replaced(_running: str) -> bool:
        (fake.install_dir / deploy.SOURCE_STAMP).write_text("a branch's", encoding="utf-8")
        return True

    monkeypatch.setattr(deploy, "tests_passed", replaced)
    assert fake.main("--if-stale", "--no-drill") == 0
    assert deploy.is_stale(fake.install_dir, deploy.SOURCE)
    assert deploy.was_installed()


def test_main_records_no_install_when_the_swap_fails(monkeypatch, tmp_path):
    fake = FakeDeploy(monkeypatch, tmp_path)
    assert fake.main() == 0
    assert deploy.install_record().read_text(encoding="utf-8") == deploy.source_digest(
        deploy.SOURCE
    )

    def fail(*_args: object) -> None:
        raise PermissionError("held")

    monkeypatch.setattr(deploy, "install", fail)
    with pytest.raises(PermissionError):
        fake.main()
    assert not deploy.was_installed(), "the earlier run's record must not stand for this one"


def test_csc_command_builds_windowless_exe_with_references():
    cmd = deploy.csc_command(Path("csc.exe"), Path("src.cs"), Path("out.exe"))
    assert cmd[0] == "csc.exe" and cmd[-1] == "src.cs"
    assert "/target:winexe" in cmd and "/out:out.exe" in cmd
    assert {f"/r:{r}" for r in deploy.REFERENCES} <= set(cmd)
    assert "/win32icon:src.ico" in cmd


def test_the_helpers_icon_file_is_beside_its_source():
    icon = deploy.SOURCE.with_suffix(".ico")
    assert icon.read_bytes()[:4] == b"\x00\x00\x01\x00"


def test_find_csc_missing_returns_none(tmp_path):
    assert deploy.find_csc(str(tmp_path)) is None


def test_find_csc_found(tmp_path):
    csc = tmp_path / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    csc.parent.mkdir(parents=True)
    csc.write_bytes(b"")
    assert deploy.find_csc(str(tmp_path)) == csc


def test_install_swaps_exe_and_removes_old(tmp_path):
    (tmp_path / "TvShell.exe").write_bytes(b"old")
    staged = tmp_path / "TvShell.new.exe"
    staged.write_bytes(b"new")
    target = deploy.install(staged, tmp_path)
    assert target.read_bytes() == b"new"
    assert not staged.exists()
    assert not (tmp_path / "TvShell.prev.exe").exists()


def locked(monkeypatch, *names: str) -> None:
    """Make these files undeletable, as a running exe is (it can still be renamed)."""
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name in names and self.exists():
            raise PermissionError(13, "in use", str(self))
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)


def test_install_clears_old_asides_once_nothing_runs_from_them(tmp_path):
    (tmp_path / "TvShell.exe").write_bytes(b"current")
    (tmp_path / "TvShell.prev.exe").write_bytes(b"older")
    (tmp_path / "TvShell.prev-1.exe").write_bytes(b"older still")
    staged = tmp_path / "TvShell.new.exe"
    staged.write_bytes(b"new")
    deploy.install(staged, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["TvShell.exe"]


def test_free_aside_skips_names_in_use(tmp_path):
    assert deploy.free_aside(tmp_path) == tmp_path / "TvShell.prev.exe"
    (tmp_path / "TvShell.prev.exe").write_bytes(b"")
    (tmp_path / "TvShell.prev-1.exe").write_bytes(b"")
    assert deploy.free_aside(tmp_path) == tmp_path / "TvShell.prev-2.exe"


def test_remove_asides_keeps_the_held_one_and_the_installed_exe(monkeypatch, tmp_path):
    for name in ("TvShell.exe", "TvShell.prev.exe", "TvShell.prev-1.exe", "TvShell.new.exe"):
        (tmp_path / name).write_bytes(b"")
    locked(monkeypatch, "TvShell.prev-1.exe")
    deploy.remove_asides(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "TvShell.exe",
        "TvShell.new.exe",
        "TvShell.prev-1.exe",
    ]


def test_install_with_old_exe_still_running(monkeypatch, tmp_path):
    # regression: a launcher running from the exe set aside by the previous deploy made
    # the next deploy crash after it had already stopped the helper
    (tmp_path / "TvShell.prev.exe").write_bytes(b"older, still running")
    (tmp_path / "TvShell.exe").write_bytes(b"old")
    staged = tmp_path / "TvShell.new.exe"
    staged.write_bytes(b"new")
    locked(monkeypatch, "TvShell.prev.exe")
    assert deploy.install(staged, tmp_path).read_bytes() == b"new"
    assert (tmp_path / "TvShell.prev.exe").read_bytes() == b"older, still running"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["TvShell.exe", "TvShell.prev.exe"]


def test_install_keeps_a_running_old_exe_aside_and_sweeps_it_later(monkeypatch, tmp_path):
    (tmp_path / "TvShell.prev.exe").write_bytes(b"older, still running")
    (tmp_path / "TvShell.exe").write_bytes(b"old, still running")
    staged = tmp_path / "TvShell.new.exe"
    staged.write_bytes(b"new")
    locked(monkeypatch, "TvShell.prev.exe", "TvShell.prev-1.exe")
    deploy.install(staged, tmp_path)
    assert (tmp_path / "TvShell.prev-1.exe").read_bytes() == b"old, still running"
    monkeypatch.undo()  # both launchers have exited
    staged.write_bytes(b"newer")
    deploy.install(staged, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["TvShell.exe"]
    assert (tmp_path / "TvShell.exe").read_bytes() == b"newer"


def test_install_into_empty_dir(tmp_path):
    staged = tmp_path / "TvShell.new.exe"
    staged.write_bytes(b"new")
    assert deploy.install(staged, tmp_path).read_bytes() == b"new"


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        ('[{"ProcessId":1,"CommandLine":"a"},{"ProcessId":2,"CommandLine":"b"}]', [1, 2]),
        ('{"ProcessId":7,"CommandLine":"a"}', [7]),  # PowerShell unwraps a single result
        ("", []),
    ],
)
def test_running_tvshell_parses_powershell_json(monkeypatch, stdout, expected):
    monkeypatch.setattr(
        deploy.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=stdout, stderr=""),
    )
    assert [p["ProcessId"] for p in deploy.running_tvshell()] == expected


def test_main_build_only(monkeypatch, capsys):
    built = []
    monkeypatch.setattr(deploy, "build", built.append)
    assert deploy.main(["--build"]) == 0
    assert built == [deploy.REPO / "logs" / "TvShell.exe"]


class FakeDeploy:
    """`deploy.main` with the compiler, the tests, the processes and the live checks faked.

    `calls` is what it did to the machine, in order; `verified` is what it asked the live
    checks for.
    """

    def __init__(self, monkeypatch, tmp_path, green=True, checks=(), running=()):
        self.calls: list = []
        self.verified: list[dict] = []
        self.install_dir = tmp_path / "install"
        self.install_dir.mkdir()
        monkeypatch.setattr(deploy, "REPO", tmp_path / "repo")
        # Never the real Kodi's: no database here unless a test makes one.
        self.slyguy_db = tmp_path / "slyguy" / "settings.db"
        monkeypatch.setattr(deploy.slyguy, "default_db", lambda: self.slyguy_db)
        self.kodi_profile = tmp_path / "kodi" / "userdata"
        monkeypatch.setattr(deploy.kodi_keymap, "default_profile", lambda: self.kodi_profile)
        # Nor the real Equalizer APO's: no config here unless a test makes one.
        self.speaker_config = tmp_path / "EqualizerAPO" / "config.txt"
        monkeypatch.setattr(deploy.speaker, "CONFIG", self.speaker_config)

        def build(out: Path) -> None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"new")

        def run_checks(install_dir, drill, since):
            self.verified.append({"install_dir": install_dir, "drill": drill, "since": since})
            return list(checks)

        monkeypatch.setattr(deploy, "build", build)

        def start_tests(built: Path) -> str:
            self.calls.append("tests started")
            return "the test run"

        def tests_passed(running: str) -> bool:
            assert running == "the test run"
            self.calls.append("tests awaited")
            return green

        monkeypatch.setattr(deploy, "start_tests", start_tests)
        monkeypatch.setattr(deploy, "tests_passed", tests_passed)
        monkeypatch.setattr(deploy, "running_tvshell", lambda: list(running))
        monkeypatch.setattr(deploy.subprocess, "run", lambda argv, **_k: self.calls.append(argv))
        monkeypatch.setattr(deploy.subprocess, "Popen", lambda argv, **_k: self.calls.append(argv))
        monkeypatch.setattr(deploy.verify, "run", run_checks)
        monkeypatch.setattr(
            deploy.verify, "write_artifact", lambda _checks: tmp_path / "verify.json"
        )
        # Kept out of `calls`: the real registry is never touched, and the order of what
        # the deploy does to the helper is asserted on its own.
        self.startup: list[Path] = []

        # Not named `exe`: a parameter of that name is how test_helper_coverage tells a
        # module that runs the built helper, and this fake never runs it.
        def ensure(installed: Path) -> str:
            self.startup.append(installed)
            return f"startup: Windows starts {installed} at sign-in"

        monkeypatch.setattr(deploy.startup, "ensure", ensure)
        self.off = False  # in Windows' Startup apps
        monkeypatch.setattr(deploy.startup, "is_off", lambda: self.off)

    def main(self, *args: str) -> int:
        return deploy.main(["--install-dir", str(self.install_dir), *args])

    @property
    def installed(self) -> Path:
        return self.install_dir / "TvShell.exe"


def test_main_installs_and_restarts_only_the_helper(monkeypatch, tmp_path):
    fake = FakeDeploy(
        monkeypatch,
        tmp_path,
        running=[
            {"ProcessId": 11, "CommandLine": "TvShell.exe"},
            {"ProcessId": 12, "CommandLine": "TvShell.exe kodi tv"},
        ],
    )
    assert fake.main() == 0
    # The install never waits for the tests: they start, the helper is swapped and
    # restarted, and only then is their verdict read.
    assert fake.calls == [
        "tests started",
        ["taskkill", "/PID", "11", "/F"],
        deploy.start_command(fake.installed),
        "tests awaited",
    ]
    assert fake.installed.read_bytes() == b"new"
    assert not (fake.install_dir / "TvShell.new.exe").exists()


def test_the_helper_is_started_by_the_shell_not_as_the_deploys_child(monkeypatch):
    # Regression (2026-12-25): a deploy ended with its process tree took the helper with it.
    monkeypatch.setenv("WINDIR", "C:/Windows")
    shell, opened = deploy.start_command(Path("C:/t/TvShell.exe"))
    assert Path(shell) == Path("C:/Windows/explorer.exe")
    assert Path(opened) == Path("C:/t/TvShell.exe")


def test_main_does_not_start_a_helper_switched_off_in_startup_apps(monkeypatch, tmp_path, capsys):
    # A merge installed every half hour would bring back what the owner turned off.
    fake = FakeDeploy(monkeypatch, tmp_path)
    fake.off = True
    assert fake.main() == 0
    assert fake.installed.read_bytes() == b"new"
    assert fake.calls == ["tests started", "tests awaited"]
    assert "not started" in capsys.readouterr().out


def test_main_restarts_a_running_helper_though_it_is_switched_off(monkeypatch, tmp_path):
    # Started by hand for the evening: the new build replaces it.
    fake = FakeDeploy(
        monkeypatch, tmp_path, running=[{"ProcessId": 11, "CommandLine": "TvShell.exe"}]
    )
    fake.off = True
    assert fake.main() == 0
    assert deploy.start_command(fake.installed) in fake.calls


def test_main_installs_even_when_the_helper_tests_fail(monkeypatch, tmp_path, capsys):
    # Red tests are a report, not a refusal: the fix is on the TV and the exit code says
    # there is something to repair.
    fake = FakeDeploy(
        monkeypatch,
        tmp_path,
        green=False,
        running=[{"ProcessId": 11, "CommandLine": "TvShell.exe"}],
    )
    fake.installed.write_bytes(b"old")
    assert fake.main() == 1
    assert fake.installed.read_bytes() == b"new"
    assert deploy.start_command(fake.installed) in fake.calls
    assert len(fake.verified) == 1
    out = capsys.readouterr().out
    assert "tests: FAILED on the build that is now installed" in out
    assert "deploy-tests.log" in out


def test_the_line_a_session_waits_for_is_printed_before_the_tests_end(
    monkeypatch, tmp_path, capsys
):
    # A session with a deploy in the background slept 45 s and read the helper's log to
    # learn that the install was done (devkit ledger 5021a3b7). CLAUDE.md now names the
    # line to watch the deploy's output for, so it must be that line, and out by then.
    named = re.search(
        r"for\s+`([^`]+)`,\s+printed\s+before\s+the\s+tests\s+end",
        (Path(__file__).parent.parent / "CLAUDE.md").read_text(encoding="utf-8"),
    )
    assert named, "CLAUDE.md does not say which line of a deploy to wait for"
    fake = FakeDeploy(monkeypatch, tmp_path)
    printed_by_then: list[str] = []

    def tests_passed(_running: str) -> bool:
        printed_by_then.append(capsys.readouterr().out)
        return True

    monkeypatch.setattr(deploy, "tests_passed", tests_passed)
    assert fake.main() == 0
    assert named[1] in printed_by_then[0]


def test_main_runs_the_tests_on_every_deploy():
    # The tests block nothing, so nothing needs a flag to skip them, and none exists:
    # every deploy says what it broke.
    with pytest.raises(SystemExit):
        deploy.main(["--skip-tests"])
    parser_flags = {"--build", "--install-dir", "--no-drill", "--if-stale", "--spare-try"}
    source = Path(deploy.__file__).read_text(encoding="utf-8")
    assert set(re.findall(r'add_argument\(\s*"(--[\w-]+)"', source)) == parser_flags


def test_source_digest_ignores_line_endings(tmp_path):
    lf, crlf, other = (tmp_path / name for name in ("lf.cs", "crlf.cs", "other.cs"))
    lf.write_bytes(b"a\nb\n")
    crlf.write_bytes(b"a\r\nb\r\n")
    other.write_bytes(b"a\nc\n")
    assert deploy.source_digest(lf) == deploy.source_digest(crlf) != deploy.source_digest(other)


def test_is_stale(tmp_path):
    source = tmp_path / "TvShell.cs"
    source.write_bytes(b"one\n")
    assert deploy.is_stale(tmp_path, source), "nothing installed, or before the stamp"
    stamp = tmp_path / deploy.SOURCE_STAMP
    stamp.write_text(deploy.source_digest(source), encoding="utf-8")
    assert deploy.is_stale(tmp_path, source), "a stamp with no exe beside it"
    (tmp_path / "TvShell.exe").write_bytes(b"exe")
    assert not deploy.is_stale(tmp_path, source)
    source.write_bytes(b"two\n")
    assert deploy.is_stale(tmp_path, source)


def test_main_if_stale_installs_once(monkeypatch, tmp_path):
    fake = FakeDeploy(monkeypatch, tmp_path)
    assert fake.main("--if-stale", "--no-drill") == 0
    assert fake.installed.read_bytes() == b"new"
    done = list(fake.calls)
    assert fake.main("--if-stale", "--no-drill") == 0
    assert fake.calls == done, "the same source is not installed again"
    assert fake.main("--no-drill") == 0
    assert len(fake.calls) > len(done), "a plain deploy always installs"


def test_live_try_ends_after_the_hold(tmp_path):
    noon = dt.datetime(2026, 12, 25, 12, 0)
    assert deploy.live_try(tmp_path, noon) == "", "nothing was ever tried"
    deploy.mark_try(tmp_path, noon)
    said = deploy.live_try(tmp_path, noon + dt.timedelta(minutes=4))
    assert str(deploy.REPO) in said and "until 12:30" in said
    assert deploy.live_try(tmp_path, noon + deploy.TRY_HOLD) == ""
    assert deploy.live_try(tmp_path, noon - dt.timedelta(hours=1)) == "", "a clock set back"


@pytest.mark.parametrize("text", ["", "not a time\nC:/tree\n", "2026-12-25T12:00:00+00:00\n"])
def test_a_try_stamp_that_cannot_be_read_holds_nothing(tmp_path, text):
    (tmp_path / deploy.TRY_STAMP).write_text(text, encoding="utf-8")
    assert deploy.live_try(tmp_path, dt.datetime(2026, 12, 25, 12, 1)) == ""


def test_record_install_marks_a_sessions_build_and_clears_the_mark_for_the_merged_one(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(deploy, "install_record", lambda: tmp_path / "installed.sha256")
    (tmp_path / "TvShell.exe").write_bytes(b"exe")
    now = dt.datetime.now()
    assert deploy.reason_to_leave(tmp_path, if_stale=True, spare_try=True) == ""
    deploy.record_install(tmp_path, merged=False, now=now)
    assert deploy.was_installed()
    assert "is being tried" in deploy.reason_to_leave(tmp_path, if_stale=False, spare_try=True)
    assert "nothing to do" in deploy.reason_to_leave(tmp_path, if_stale=True, spare_try=True)
    assert deploy.reason_to_leave(tmp_path, if_stale=False, spare_try=False) == ""
    deploy.record_install(tmp_path, merged=True, now=now)
    assert deploy.live_try(tmp_path, now) == ""


def test_argument_parser_installs_over_a_try_unless_told_not_to():
    args = deploy.argument_parser().parse_args([])
    assert not args.spare_try and not args.if_stale


def test_a_sessions_deploy_is_spared_by_the_merged_one_until_it_is_put_in(
    monkeypatch, tmp_path, capsys
):
    """Regression (2026-12-25): a branch's helper was replaced four minutes into a live try."""
    fake = FakeDeploy(monkeypatch, tmp_path)
    assert fake.main("--no-drill") == 0
    (fake.install_dir / deploy.SOURCE_STAMP).write_text("a branch's", encoding="utf-8")
    done = list(fake.calls)
    assert fake.main("--if-stale", "--no-drill", "--spare-try") == 0
    assert fake.calls == done
    assert "not installed: " in capsys.readouterr().out
    assert fake.main("--if-stale", "--no-drill") == 0
    assert len(fake.calls) > len(done), "without the flag it goes in"
    assert not (fake.install_dir / deploy.TRY_STAMP).exists(), "the merged helper is no try"


def test_main_keeps_the_kodi_settings_even_with_nothing_to_install(monkeypatch, tmp_path, capsys):
    # Regression, 2026-12-08: with use_ia_hls_live off, Kodi's own demuxer froze every
    # Pluto channel. devkit's job deploys with --if-stale after every merge; the setting
    # must hold on those runs too.
    fake = FakeDeploy(monkeypatch, tmp_path)
    fake.slyguy_db.parent.mkdir()
    with closing(sqlite3.connect(fake.slyguy_db)) as conn, conn:
        conn.execute(
            "CREATE TABLE settings (addon_id TEXT, key TEXT, value TEXT, PRIMARY KEY (addon_id, key))"
        )
    assert fake.main("--if-stale", "--no-drill") == 0
    assert deploy.slyguy.list_values(fake.slyguy_db) == {"use_ia_hls_live": True}
    assert "SlyGuy settings stored: {'use_ia_hls_live': True}" in capsys.readouterr().out
    deploy.slyguy.set_value(fake.slyguy_db, "use_ia_hls_live", False)  # a reset in Kodi's settings
    done = list(fake.calls)
    assert fake.main("--if-stale", "--no-drill") == 0
    assert fake.calls == done, "nothing installed"
    assert deploy.slyguy.list_values(fake.slyguy_db) == {"use_ia_hls_live": True}


def test_main_installs_when_the_kodi_settings_cannot_be_stored(monkeypatch, tmp_path, capsys):
    fake = FakeDeploy(monkeypatch, tmp_path)

    def locked(_db):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(deploy.slyguy, "ensure", locked)
    assert fake.main("--no-drill") == 0
    assert fake.installed.read_bytes() == b"new"
    assert "could not store" in capsys.readouterr().out


def test_main_build_only_leaves_the_kodi_settings_alone(monkeypatch, tmp_path):
    monkeypatch.setattr(deploy, "build", lambda _out: None)
    monkeypatch.setattr(
        deploy.slyguy, "ensure", lambda _db: pytest.fail("--build touched Kodi's settings")
    )
    assert deploy.main(["--build"]) == 0


def test_main_writes_the_speaker_chain_even_with_nothing_to_install(monkeypatch, tmp_path, capsys):
    # Regression, 2026-12-11: the speaker's chain was edited by hand and had no leveller;
    # quiet and loud audio came out 37 dB apart. Every deploy writes it now.
    fake = FakeDeploy(monkeypatch, tmp_path)
    fake.speaker_config.parent.mkdir()
    fake.speaker_config.write_text(
        f"Device: {deploy.speaker.GUID}\nPreamp: 18 dB\n", encoding="utf-8"
    )
    assert fake.main("--if-stale", "--no-drill") == 0
    assert "speaker chain written" in capsys.readouterr().out
    text = fake.speaker_config.read_text(encoding="utf-8")
    assert deploy.speaker.section(text) == deploy.speaker.CHAIN
    fake.speaker_config.write_text(f"Device: {deploy.speaker.GUID}\nPreamp: 0 dB\n")  # a hand edit
    done = list(fake.calls)
    assert fake.main("--if-stale", "--no-drill") == 0
    assert fake.calls == done, "nothing installed"
    assert deploy.speaker.section(fake.speaker_config.read_text()) == deploy.speaker.CHAIN


def test_main_keeps_the_kodi_keymap_even_with_nothing_to_install(monkeypatch, tmp_path, capsys):
    fake = FakeDeploy(monkeypatch, tmp_path)
    assert fake.main("--no-drill") == 0
    assert "Kodi keymap" not in capsys.readouterr().out, "no Kodi: nothing written, nothing said"
    fake.kodi_profile.mkdir(parents=True)
    assert fake.main("--if-stale", "--no-drill") == 0
    assert (fake.kodi_profile / "keymaps" / deploy.kodi_keymap.NAME).exists()
    assert "Kodi keymap written" in capsys.readouterr().out


def test_main_installs_when_the_kodi_keymap_cannot_be_written(monkeypatch, tmp_path, capsys):
    fake = FakeDeploy(monkeypatch, tmp_path)

    def denied(_profile):
        raise PermissionError("access is denied")

    monkeypatch.setattr(deploy.kodi_keymap, "ensure", denied)
    assert fake.main("--no-drill") == 0
    assert fake.installed.read_bytes() == b"new"
    assert "Kodi keymap: could not write" in capsys.readouterr().out


def test_keep_kodi_keymap_says_nothing_when_it_held(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(deploy.kodi_keymap, "default_profile", lambda: tmp_path)
    deploy.keep_kodi_keymap()
    assert "Kodi keymap written" in capsys.readouterr().out
    deploy.keep_kodi_keymap()
    assert capsys.readouterr().out == ""


def test_keep_speaker_chain_says_nothing_when_it_held(monkeypatch, capsys):
    monkeypatch.setattr(deploy.speaker, "ensure", lambda _c=None: False)
    deploy.keep_speaker_chain()
    monkeypatch.setattr(deploy.speaker, "ensure", lambda _c=None: None)  # no Equalizer APO
    deploy.keep_speaker_chain()
    assert capsys.readouterr().out == ""


def test_main_installs_when_the_speaker_chain_cannot_be_written(monkeypatch, tmp_path, capsys):
    fake = FakeDeploy(monkeypatch, tmp_path)

    def denied(_config=None):
        raise PermissionError("access is denied")

    monkeypatch.setattr(deploy.speaker, "ensure", denied)
    assert fake.main("--no-drill") == 0
    assert fake.installed.read_bytes() == b"new"
    assert "speaker chain: could not write" in capsys.readouterr().out


def test_main_build_only_leaves_the_speaker_chain_alone(monkeypatch, tmp_path):
    monkeypatch.setattr(deploy, "build", lambda _out: None)
    monkeypatch.setattr(
        deploy.speaker, "ensure", lambda _c=None: pytest.fail("--build touched the speaker")
    )
    assert deploy.main(["--build"]) == 0


def test_main_points_the_startup_entry_at_the_installed_helper_on_every_deploy(
    monkeypatch, tmp_path, capsys
):
    # regression: nothing wrote the entry, it went, and a reboot left the TV with no helper
    fake = FakeDeploy(monkeypatch, tmp_path)
    assert fake.main("--if-stale", "--no-drill") == 0
    assert fake.main("--if-stale", "--no-drill") == 0
    # The second deploy installed nothing, and still put the entry back.
    assert fake.startup == [fake.installed, fake.installed]
    assert "startup: Windows starts" in capsys.readouterr().out


def test_main_installs_when_the_startup_entry_cannot_be_written(monkeypatch, tmp_path, capsys):
    fake = FakeDeploy(monkeypatch, tmp_path)

    def denied(_installed):
        raise PermissionError("access is denied")

    monkeypatch.setattr(deploy.startup, "ensure", denied)
    assert fake.main("--no-drill") == 0
    assert fake.installed.read_bytes() == b"new"
    assert "could not write the startup entry" in capsys.readouterr().out


def test_main_build_only_leaves_the_startup_entry_alone(monkeypatch, tmp_path):
    fake = FakeDeploy(monkeypatch, tmp_path)
    assert fake.main("--build") == 0
    assert fake.startup == []


def test_main_checks_the_installed_helper_at_work_and_drills_the_displays(monkeypatch, tmp_path):
    fake = FakeDeploy(monkeypatch, tmp_path, checks=[verify.Check("helper", True, "running")])
    before = dt.datetime.now().replace(microsecond=0)
    assert fake.main() == 0
    (asked,) = fake.verified
    assert asked["install_dir"] == fake.install_dir
    assert asked["drill"] is True
    # Only what is logged from the new helper's start on counts.
    assert before <= asked["since"] <= dt.datetime.now()


def test_main_no_drill_leaves_only_the_drill_out(monkeypatch, tmp_path):
    fake = FakeDeploy(monkeypatch, tmp_path)
    assert fake.main("--no-drill") == 0
    assert [asked["drill"] for asked in fake.verified] == [False]


def test_main_is_red_when_the_installed_helper_fails_a_live_check(monkeypatch, tmp_path, capsys):
    checks = [
        verify.Check("helper", True, "running"),
        verify.Check("displays", False, "the TV is the primary display"),
    ]
    fake = FakeDeploy(monkeypatch, tmp_path, checks=checks)
    assert fake.main() == 1
    assert fake.installed.read_bytes() == b"new"
    out = capsys.readouterr().out
    assert "FAIL displays: the TV is the primary display" in out
    assert "verify: FAILED (displays)" in out


def test_main_restarts_the_old_helper_when_the_swap_fails(monkeypatch, tmp_path):
    fake = FakeDeploy(
        monkeypatch, tmp_path, running=[{"ProcessId": 11, "CommandLine": "TvShell.exe"}]
    )
    fake.installed.write_bytes(b"old")

    def fail(*_a):
        raise OSError("disk full")

    monkeypatch.setattr(deploy, "install", fail)
    with pytest.raises(OSError, match="disk full"):
        fake.main()
    assert fake.calls == [
        "tests started",
        ["taskkill", "/PID", "11", "/F"],
        deploy.start_command(fake.installed),
    ]


def test_tests_command_selects_the_helper_tests_after_addopts(tmp_path):
    argv = deploy.tests_command(tmp_path / "r.xml")
    assert argv[:3] == [sys.executable, "-m", "pytest"]
    assert argv[argv.index("helper") - 1] == "-m"
    assert argv.index("helper") > argv.index("pytest")
    assert str(deploy.REPO / "tests") in argv
    assert argv[-1] == f"--junitxml={tmp_path / 'r.xml'}"


def test_tests_command_runs_under_the_interpreter_it_is_given(tmp_path):
    argv = deploy.tests_command(tmp_path / "r.xml", "venv-python")
    assert argv[:3] == ["venv-python", "-m", "pytest"]


def _vendored_toolchain(monkeypatch, repo, answer):
    """A `repo` holding a vendored toolchain whose `rerun_target` answers `answer`."""
    hooks = repo / "scripts" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "toolchain.py").write_text("", encoding="utf-8")
    asked = []

    def rerun_target(root, module):
        asked.append((root, module))
        return answer

    monkeypatch.setitem(sys.modules, "toolchain", types.SimpleNamespace(rerun_target=rerun_target))
    monkeypatch.setattr(sys, "path", list(sys.path))
    return asked


def test_tests_python_is_the_trees_venv_when_this_interpreter_has_no_pytest(monkeypatch, tmp_path):
    """e20a01a4: a deploy from a bare `claude --worktree` tree ran its tests under the
    machine's Python, which has no pytest, and reported FAILED with no test run."""
    venv = tmp_path / ".venv" / "Scripts" / "python.exe"
    asked = _vendored_toolchain(monkeypatch, tmp_path, venv)
    assert deploy.tests_python(tmp_path) == str(venv)
    assert asked == [(tmp_path, "pytest")]


def test_tests_python_stays_here_when_the_toolchain_says_so(monkeypatch, tmp_path):
    _vendored_toolchain(monkeypatch, tmp_path, None)
    assert deploy.tests_python(tmp_path) == sys.executable


def test_tests_python_stays_here_without_a_vendored_toolchain(tmp_path):
    assert deploy.tests_python(tmp_path) == sys.executable


def test_start_tests_runs_under_the_trees_venv(monkeypatch, tmp_path):
    monkeypatch.setattr(deploy, "REPO", tmp_path)
    _vendored_toolchain(monkeypatch, tmp_path, tmp_path / "venv-python")
    seen = {}
    monkeypatch.setattr(deploy.subprocess, "Popen", lambda argv, **_: seen.update(argv=argv))
    deploy.start_tests(tmp_path / "TvShell.exe")
    assert seen["argv"][0] == str(tmp_path / "venv-python")


def test_start_tests_judges_the_built_exe_without_waiting(monkeypatch, tmp_path):
    monkeypatch.setattr(deploy, "REPO", tmp_path)
    seen = {}

    def popen(argv, **kwargs):
        seen.update(kwargs, argv=argv)
        kwargs["stdout"].write(b"1 failed\n")
        return "running"

    monkeypatch.setattr(deploy.subprocess, "Popen", popen)
    assert deploy.start_tests(tmp_path / "built" / "TvShell.exe") == "running"
    assert seen["argv"] == deploy.tests_command(tmp_path / "logs" / "deploy-tests.xml")
    assert seen["env"][deploy.TEST_EXE_ENV] == str(tmp_path / "built" / "TvShell.exe")
    assert seen["cwd"] == tmp_path
    assert seen["stderr"] == subprocess.STDOUT
    assert (tmp_path / "logs" / "deploy-tests.log").read_bytes() == b"1 failed\n"


class FakeRun:
    def __init__(self, code=0, hangs=False):
        self.code, self.hangs, self.killed = code, hangs, False

    def wait(self, timeout):
        if self.hangs:
            raise subprocess.TimeoutExpired("pytest", timeout)
        return self.code

    def kill(self):
        self.killed = True


@pytest.mark.parametrize(("code", "passed"), [(0, True), (1, False), (5, False)])
def test_tests_passed_reads_the_exit_code(code, passed):
    # 5 is pytest's "collected nothing": a run of no test is not a pass.
    assert deploy.tests_passed(FakeRun(code)) is passed


def test_tests_passed_calls_a_hung_run_red_and_ends_it():
    run = FakeRun(hangs=True)
    assert deploy.tests_passed(run, timeout=1) is False
    assert run.killed


def test_build_reports_compiler_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(deploy, "REPO", tmp_path)
    (tmp_path / "logs").mkdir()
    monkeypatch.setattr(deploy, "find_csc", lambda: Path("csc.exe"))
    monkeypatch.setattr(
        deploy.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 1, stdout="error CS1002", stderr=""),
    )
    with pytest.raises(SystemExit, match="build failed"):
        deploy.build(tmp_path / "out.exe")
    assert "CS1002" in (tmp_path / "logs" / "build-helper.log").read_text()


def test_build_in_a_checkout_without_logs_dir(monkeypatch, tmp_path):
    # regression: a fresh worktree has no logs/ (it is ignored), and the build crashed
    # writing its compiler log there instead of building
    monkeypatch.setattr(deploy, "REPO", tmp_path)
    monkeypatch.setattr(deploy, "find_csc", lambda: Path("csc.exe"))
    monkeypatch.setattr(
        deploy.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="ok", stderr=""),
    )
    deploy.build(tmp_path / "logs" / "TvShell.exe")
    assert (tmp_path / "logs" / "build-helper.log").read_text() == "ok"


def test_build_without_compiler(monkeypatch, tmp_path):
    monkeypatch.setattr(deploy, "find_csc", lambda: None)
    with pytest.raises(SystemExit, match="compiler not found"):
        deploy.build(tmp_path / "out.exe")


@pytest.mark.ci_e2e
def test_helper_source_compiles(tmp_path, monkeypatch):
    if deploy.find_csc() is None:
        pytest.fail(
            "the .NET Framework C# compiler (Framework64/v4.0.30319/csc.exe) is not on this PC"
        )
    monkeypatch.setattr(deploy, "REPO", tmp_path)
    (tmp_path / "logs").mkdir()
    deploy.build(tmp_path / "TvShell.exe")
    assert (tmp_path / "TvShell.exe").stat().st_size > 0


def test_keep_kodi_settings(monkeypatch, tmp_path, capsys):
    db = tmp_path / "settings.db"
    monkeypatch.setattr(deploy.slyguy, "default_db", lambda: db)
    deploy.keep_kodi_settings()
    assert capsys.readouterr().out == "", "no Kodi: nothing stored, nothing said"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "CREATE TABLE settings (addon_id TEXT, key TEXT, value TEXT, PRIMARY KEY (addon_id, key))"
        )
    deploy.keep_kodi_settings()
    assert deploy.slyguy.list_values(db) == deploy.slyguy.REQUIRED
    assert "SlyGuy settings stored" in capsys.readouterr().out
    deploy.keep_kodi_settings()
    assert capsys.readouterr().out == "", "already stored: nothing said"
