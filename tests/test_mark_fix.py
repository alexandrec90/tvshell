"""A mark starts devkit's health check at once, so a fixer is sent without waiting (``MarkFix``).

The mark's ERROR used to wait for devkit's next half-hourly fire. The command is
checked through ``mark-fix <devkit dir>``, and the start through ``mark-fix-start`` against a
stand-in devkit whose ``scripts/e2e-pass.py`` writes down the arguments it was given.
"""

from __future__ import annotations

import os
import subprocess
import time

import pytest

COVERS = (
    "MarkFix.Command",
    "MarkFix.Start",
    "MarkFix.Cli",
    "MarkFix.StartCli",
    "mode:mark-fix",
    "mode:mark-fix-start",
)

USAGE = 254


def run(exe, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), *args], capture_output=True, text=True, check=False, timeout=30, env=env
    )


def test_the_command_runs_devkits_health_check_now(exe):
    done = run(exe, "mark-fix", r"C:\dev\devkit")
    assert done.returncode == 0
    program, arguments = done.stdout.splitlines()
    # Regression (2026-11-29 11:31): pythonw is not on this PC's PATH, so the mark sent no one.
    assert program == "python"
    # Regression (2026-12-09 21:35): `run --no-wait tvshell` runs only the local test tier,
    # which does not read health, so the mark's ERROR was never seen and no fixer went.
    # `--due` is the fire that runs the health check, idle PC or not.
    assert arguments == '"C:\\dev\\devkit\\scripts\\e2e-pass.py" run --due'


@pytest.mark.parametrize("devkit", ["", "   "])
def test_no_devkit_no_command(exe, devkit):
    assert run(exe, "mark-fix", devkit).returncode == 1


@pytest.mark.parametrize("args", [(), ("a", "b")])
def test_mark_fix_usage(exe, args):
    assert run(exe, "mark-fix", *args).returncode == USAGE


FAKE_PASS = (
    "import pathlib, sys\n"
    "pathlib.Path(__file__).with_name('called.txt').write_text(' '.join(sys.argv[1:]))\n"
)


def test_start_runs_the_pass(exe, tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "e2e-pass.py").write_text(FAKE_PASS, encoding="utf-8")
    env = {**os.environ, "DEVKIT_DIR": str(tmp_path)}
    assert run(exe, "mark-fix-start", env=env).returncode == 0
    called = scripts / "called.txt"
    for _ in range(100):
        if called.exists():
            break
        time.sleep(0.2)
    assert called.read_text() == "run --due"


def test_start_without_devkit_sends_nothing(exe):
    env = {k: v for k, v in os.environ.items() if k != "DEVKIT_DIR"}
    assert run(exe, "mark-fix-start", env=env).returncode == 1


def test_mark_fix_start_usage(exe):
    assert run(exe, "mark-fix-start", "x").returncode == USAGE
