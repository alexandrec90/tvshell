"""Build the TvShell helper from ``helper/TvShell.cs``, install it at once, and test it meanwhile.

A fix reaches the TV as soon as it compiles. Nothing but a build failure stops the
install; the tests run beside it and say afterwards what the fix broke.

1. **Build**, with the C# compiler that ships with .NET Framework (no SDK needed).
2. **Tests start**: every test of the helper (the ``helper`` marker) against that very
   binary, in the background. Their output goes to ``logs/deploy-tests.log``.
3. **Install**, without waiting for them: the new exe is swapped into the install
   directory and the background helper restarted. A running exe cannot be overwritten on
   Windows but can be renamed, so the old one is moved aside first; a launcher still
   running from it (a game or Kodi in progress) keeps running and is left alone -- only
   the helper itself is restarted, and one that was not running stays so while it is
   switched off in Windows' Startup apps. Every deploy, ``--if-stale`` with nothing to install
   included, also points Windows' startup entry at the installed exe (``tvshell.startup``),
   and writes the speaker's Equalizer APO chain (``tvshell.speaker``) and the keymap that
   keeps the right stick off Kodi's volume (``tvshell.kodi_keymap``).
4. **Verify** (``tvshell.verify``), once the tests are done: the installed helper is judged
   on this PC as it runs, including the display drill, which makes the TV the primary
   display for real and requires the helper to undo it. Both screens flicker for a few
   seconds; ``--no-drill`` leaves that one check out, for a deploy while someone is
   watching the TV. The evidence is in ``logs/verify.json``.

Red tests or a red verify exit 1 **with the new helper in place**: the exit code is a
report of what to fix next, not a refusal.

    python -m tvshell.deploy              # build, install, test, verify
    python -m tvshell.deploy --no-drill   # the same, without the display drill
    python -m tvshell.deploy --build      # compile only, into logs/
    python -m tvshell.deploy --if-stale   # nothing when this source is what is installed

The installed source's digest is kept beside the exe (``SOURCE_STAMP``), which is how
``--if-stale`` knows. The nightly tier uses it to install what merged, with ``--spare-try``:
a deploy without ``--if-stale`` is a session trying its own build, and holds the merged
helper off for ``TRY_HOLD`` (``live_try``).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import importlib
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from tvshell import kodi_keymap, slyguy, speaker, startup, verify
from tvshell.processes import LAUNCHER_ARGS, helper_pids, is_launcher, running_tvshell
from tvshell.tiles import INSTALL_DIR

__all__ = ["LAUNCHER_ARGS", "helper_pids", "is_launcher", "running_tvshell"]

REPO = Path(__file__).resolve().parent.parent
SOURCE = REPO / "helper" / "TvShell.cs"
REFERENCES = ("System.Windows.Forms.dll", "System.Drawing.dll", "System.Management.dll")
# Names a built helper for the tests to judge instead of compiling their own
# (the `exe` fixture in tests/conftest.py).
TEST_EXE_ENV = "TVSHELL_TEST_EXE"
TESTS_MARKER = "helper"
TESTS_TIMEOUT = 600  # seconds; a hung test run is reported as red, never waited on forever


# Beside the installed exe: the digest of the source it was built from.
SOURCE_STAMP = "TvShell.source.sha256"


def source_digest(source: Path) -> str:
    """The helper source's digest, the same whatever line endings the checkout has."""
    return hashlib.sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def is_stale(install_dir: Path, source: Path) -> bool:
    """Whether the installed helper was built from anything but `source`.

    Unknown (no exe, or one from before the stamp) is stale.
    """
    try:
        stamp = (install_dir / SOURCE_STAMP).read_text(encoding="utf-8").strip()
    except OSError:
        return True
    return not (install_dir / "TvShell.exe").exists() or stamp != source_digest(source)


# Beside the installed exe: when a session put its own build on the TV, and from which tree.
TRY_STAMP = "TvShell.try.txt"
TRY_HOLD = _dt.timedelta(minutes=30)


def mark_try(install_dir: Path, now: _dt.datetime) -> None:
    """Note that this tree's helper was put on the TV by hand, at `now`."""
    stamp = f"{now.isoformat(timespec='seconds')}\n{REPO}\n"
    (install_dir / TRY_STAMP).write_text(stamp, encoding="utf-8")


def live_try(install_dir: Path, now: _dt.datetime) -> str:
    """What a session is trying on the TV, for a line that says why a merge waits; "" when
    no deploy by hand is younger than `TRY_HOLD`.

    The scheduled deploy of `origin/main` replaced a branch's helper four minutes into a
    live try, with nothing said in the session (2026-12-25, 9d3cd93d). Bounded, so a try
    its session forgot holds a merged fix off the TV for half an hour and no longer.
    """
    try:
        lines = (install_dir / TRY_STAMP).read_text(encoding="utf-8").splitlines()
        since = _dt.datetime.fromisoformat(lines[0])
        age = now - since
    except (OSError, ValueError, IndexError, TypeError):
        return ""
    if not _dt.timedelta(0) <= age < TRY_HOLD:
        return ""
    return f"{' '.join(lines[1:])} is being tried on the TV until {since + TRY_HOLD:%H:%M}"


def install_record() -> Path:
    """This tree's own note of the source its last deploy installed.

    `SOURCE_STAMP` says what is installed now; another tree's deploy may rewrite it in the
    minutes this one's tests take.
    """
    return REPO / "logs" / "deploy" / "installed.sha256"


def was_installed() -> bool:
    """Whether this tree's last deploy put this source in place, replaced since or not."""
    try:
        return install_record().read_text(encoding="utf-8") == source_digest(SOURCE)
    except OSError:
        return False


def find_csc(windir: str | None = None) -> Path | None:
    """The 64-bit .NET Framework 4 C# compiler, if present."""
    root = Path(windir or os.environ.get("WINDIR", "C:/Windows"))
    csc = root / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    return csc if csc.exists() else None


def csc_command(csc: Path, source: Path, output: Path) -> list[str]:
    """The compiler invocation for a windowless (tray) exe. Its icon, the .ico beside the
    source, is the tray's picture: Windows' Startup apps shows the exe's own."""
    refs = [f"/r:{name}" for name in REFERENCES]
    return [
        str(csc),
        "/nologo",
        "/target:winexe",
        "/optimize",
        f"/win32icon:{source.with_suffix('.ico')}",
        f"/out:{output}",
        *refs,
        str(source),
    ]


def tests_python(repo: Path) -> str:
    """The interpreter the helper tests run under: this one when it has pytest, else `repo`'s.

    `python -m tvshell.deploy` from a bare `claude --worktree` tree runs the machine's
    Python, which has no pytest, so every deploy from one reported its tests FAILED with
    none run (e20a01a4). The vendored `scripts/hooks/toolchain.py` answers that as it does
    for `scripts/run-tests.py`: the tree's `.venv`, provisioned with this project's own
    install command when it is missing. Where that copy is absent or cannot provision,
    this interpreter is the answer, and the log names why the run failed.
    """
    hooks = repo / "scripts" / "hooks"
    if not (hooks / "toolchain.py").is_file():
        return sys.executable
    if str(hooks) not in sys.path:
        sys.path.insert(0, str(hooks))
    try:
        target = importlib.import_module("toolchain").rerun_target(repo, "pytest")
    except (ImportError, AttributeError):
        return sys.executable
    return str(target) if target is not None else sys.executable


def tests_command(report: Path, python: str = sys.executable) -> list[str]:
    """The pytest run that judges a built helper, under `python`. Pure.

    `-m` comes after `addopts`, so it replaces their deselection. pytest exits 5 when it
    collected nothing, so a run of no test is red, not a pass.
    """
    return [
        python,
        "-m",
        "pytest",
        str(REPO / "tests"),
        "-m",
        TESTS_MARKER,
        "-q",
        "--tb=short",
        "-rfE",
        # This run must not rewrite the last-failed set `run-tests.py --changed` reads.
        "-p",
        "no:cacheprovider",
        f"--junitxml={report}",
    ]


def start_tests(built: Path) -> subprocess.Popen[bytes]:
    """Start every helper test against `built` and return at once; the install does not wait.

    The output goes to ``logs/deploy-tests.log`` and the junit report beside it, on a pass too.
    """
    logs = REPO / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / "deploy-tests.log").open("wb") as out:
        # The child holds its own handle to the log, so closing ours here is safe.
        return subprocess.Popen(  # noqa: S603 - our own interpreter running our own tests
            tests_command(logs / "deploy-tests.xml", tests_python(REPO)),
            cwd=REPO,
            env={**os.environ, TEST_EXE_ENV: str(built)},
            stdout=out,
            stderr=subprocess.STDOUT,
        )


def tests_passed(running: subprocess.Popen[bytes], timeout: float = TESTS_TIMEOUT) -> bool:
    """Wait for the tests `start_tests` began; True when they all passed. A hang is red."""
    try:
        return running.wait(timeout=timeout) == 0
    except subprocess.TimeoutExpired:
        running.kill()
        return False


def build(output: Path) -> None:
    csc = find_csc()
    if csc is None:
        raise SystemExit("C# compiler not found (.NET Framework 4 csc.exe)")
    log = REPO / "logs" / "build-helper.log"
    # logs/ is ignored, so a fresh checkout or worktree has none.
    log.parent.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    cmd = csc_command(csc, SOURCE, output)
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603 - local compiler
    log.write_text(result.stdout + result.stderr, encoding="utf-8")
    if result.returncode != 0:
        raise SystemExit(f"build failed; compiler output in {log}")


def start_command(exe: Path) -> list[str]:
    """What starts the installed helper: the signed-in person's shell, asked to open it. Pure.

    Never the exe itself: as the deploy's child it died with the deploy. Twice on
    2026-12-25 a deploy was ended with its process tree while its tests ran (devkit's
    two-minute limit on a re-run, Claude Code short of memory), and the TV was left with
    no helper. Opened by the shell, its parent is the running explorer.exe.
    """
    windir = Path(os.environ.get("WINDIR", "C:/Windows"))
    return [str(windir / "explorer.exe"), str(exe)]


def remove_asides(install_dir: Path) -> None:
    """Delete every set-aside ``TvShell.prev*.exe`` that nothing runs from any more.

    A launcher started from an older build (a show in progress) keeps its exe undeletable,
    possibly across several deploys; that one stays until a later deploy finds it free.
    """
    for aside in install_dir.glob("TvShell.prev*.exe"):
        try:
            aside.unlink()
        except PermissionError:
            pass


def free_aside(install_dir: Path) -> Path:
    """The first of ``TvShell.prev.exe``, ``TvShell.prev-1.exe``, ... that does not exist."""
    aside, n = install_dir / "TvShell.prev.exe", 0
    while aside.exists():
        n += 1
        aside = install_dir / f"TvShell.prev-{n}.exe"
    return aside


def install(new_exe: Path, install_dir: Path) -> Path:
    """Swap ``new_exe`` in as ``install_dir/TvShell.exe``; returns the installed path.

    A running exe cannot be deleted but can be renamed, so the current one is set aside
    under a free name rather than overwritten.
    """
    target = install_dir / "TvShell.exe"
    remove_asides(install_dir)
    if target.exists():
        target.rename(free_aside(install_dir))
    new_exe.replace(target)
    remove_asides(install_dir)
    return target


def keep_kodi_settings() -> None:
    """Store the SlyGuy settings this TV needs (``slyguy.REQUIRED``), on every deploy, the
    ``--if-stale`` one devkit runs after each merge included. A failure is printed, never a
    refusal: the helper still installs."""
    try:
        changed = slyguy.ensure(slyguy.default_db())
    except sqlite3.Error as exc:
        print(f"SlyGuy settings: could not store {slyguy.REQUIRED}: {exc}")
        return
    if changed:
        print(f"SlyGuy settings stored: {changed}")


def keep_kodi_keymap() -> None:
    """Keep the right stick off Kodi's own volume (``tvshell.kodi_keymap``), on every deploy. A
    failure is printed, never a refusal: the helper still installs."""
    try:
        changed = kodi_keymap.ensure(kodi_keymap.default_profile())
    except OSError as exc:
        print(f"Kodi keymap: could not write {kodi_keymap.NAME}: {exc}", flush=True)
        return
    if changed:
        print(f"Kodi keymap written: {kodi_keymap.NAME} (read when Kodi starts)", flush=True)


def keep_speaker_chain() -> None:
    """Write the Bose Revolve II's Equalizer APO chain (``speaker.CHAIN``), on every deploy,
    the ``--if-stale`` one included: the chain is what evens out speech and music, and hand
    edits had replaced it. A failure is printed, never a refusal: the helper still installs."""
    try:
        changed = speaker.ensure()
    except OSError as exc:
        print(f"speaker chain: could not write {speaker.CONFIG}: {exc}", flush=True)
        return
    if changed:
        print(f"speaker chain written to {speaker.CONFIG}", flush=True)


def reason_to_leave(install_dir: Path, if_stale: bool, spare_try: bool) -> str:
    """Why this deploy installs nothing, as the line it prints; "" when it installs."""
    if if_stale and not is_stale(install_dir, SOURCE):
        return "the installed helper is this source, nothing to do"
    trying = live_try(install_dir, _dt.datetime.now()) if spare_try else ""
    return f"not installed: {trying}" if trying else ""


def record_install(install_dir: Path, merged: bool, now: _dt.datetime) -> None:
    """Note what was just installed, and whether it is a session's try: `--if-stale`
    (`merged`) is how the merged helper goes in, and anything else is one."""
    digest = source_digest(SOURCE)
    (install_dir / SOURCE_STAMP).write_text(digest, encoding="utf-8")
    install_record().write_text(digest, encoding="utf-8")
    if merged:
        (install_dir / TRY_STAMP).unlink(missing_ok=True)
    else:
        mark_try(install_dir, now)


def argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--build", action="store_true", help="compile only, into logs/TvShell.exe")
    parser.add_argument("--install-dir", type=Path, default=INSTALL_DIR)
    parser.add_argument(
        "--no-drill",
        action="store_true",
        help="skip the display drill after installing (it flickers both screens for a few seconds)",
    )
    parser.add_argument(
        "--if-stale",
        action="store_true",
        help="do nothing when the installed helper was built from this very source",
    )
    parser.add_argument(
        "--spare-try",
        action="store_true",
        help="install nothing over a helper a session put on the TV in the last half hour",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = argument_parser().parse_args(argv)

    if args.build:
        build(REPO / "logs" / "TvShell.exe")
        print(f"built {REPO / 'logs' / 'TvShell.exe'}")
        return 0
    keep_kodi_settings()
    keep_kodi_keymap()
    keep_speaker_chain()
    # Every deploy, an up-to-date one too: without this entry a reboot leaves the TV with
    # no helper, and nothing else ever wrote it.
    # A failure is printed, never a refusal: the helper still installs.
    try:
        print(startup.ensure(args.install_dir / "TvShell.exe"), flush=True)
    except OSError as exc:
        print(f"startup: could not write the startup entry: {exc}", flush=True)
    leave = reason_to_leave(args.install_dir, args.if_stale, args.spare_try)
    if leave:
        print(leave, flush=True)
        return 0
    # Built and judged away from the install directory, so the tests never run a helper
    # that has the real game.cfg and tv.cfg beside it.
    built = REPO / "logs" / "deploy" / "TvShell.exe"
    install_record().unlink(missing_ok=True)
    build(built)
    # Beside the install, never before it: a fix is on the TV while its tests still run.
    tests = start_tests(built)
    args.install_dir.mkdir(parents=True, exist_ok=True)
    staged = args.install_dir / "TvShell.new.exe"
    shutil.copy2(built, staged)
    started = _dt.datetime.now().replace(microsecond=0)
    running = helper_pids(running_tvshell())
    # Switched off in Startup apps and not running: a merge must not bring it back.
    wanted = bool(running) or not startup.is_off()
    for pid in running:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)  # noqa: S603, S607 - Windows' taskkill on a PID we just listed
    target = args.install_dir / "TvShell.exe"
    try:
        install(staged, args.install_dir)
        record_install(args.install_dir, args.if_stale, started)
    finally:
        # The helper is already stopped: whatever happened, start the exe that is in place,
        # so a failed swap never leaves the TV without it.
        if target.exists() and wanted:
            subprocess.Popen(start_command(target))  # noqa: S603 - Windows' shell, the installed exe
    if wanted:
        print(f"installed and restarted {target}; its tests are still running", flush=True)
    else:
        print(
            f"installed {target}, not started: it is switched off in Windows' Startup apps; "
            "its tests are still running",
            flush=True,
        )
    # The drill makes the TV primary for a moment, which a test reading the live displays
    # would see as the fault, so the live checks wait for the tests to finish.
    green = tests_passed(tests)
    if not green:
        print(
            "tests: FAILED on the build that is now installed; details in "
            f"{REPO / 'logs' / 'deploy-tests.log'}"
        )
    else:
        print("tests: passed")
    checks = verify.run(args.install_dir, drill=not args.no_drill, since=started)
    print(verify.report(checks, verify.write_artifact(checks)))
    return 0 if green and all(c.ok for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
