"""A mark starts its fixer session at once (``MarkFix``), and devkit's health check when it cannot.

The session's checkout and arguments are checked through ``mark-fix-session``. The fallback's command is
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
    "MarkFix.Checkout",
    "MarkFix.Prompt",
    "MarkFix.SessionArgs",
    "MarkFix.SessionCli",
    "mode:mark-fix-session",
)

MARK = r"C:\Users\x\AppData\Local\TvShell\marks\20261211-164215"


def session(exe, devkit: str, mark: str) -> subprocess.CompletedProcess[str]:
    return run(exe, "mark-fix-session", devkit, mark)


def test_a_mark_starts_its_fixer_session_itself(exe):
    # Regression (2026-12-11 16:40, 16:42): the marks waited on devkit's fix pass, held behind its
    # own harness work, and no fixer had gone 15 minutes later. The mark starts the session now.
    done = session(exe, r"C:\dev\devkit", MARK)
    assert done.returncode == 0
    checkout, arguments = done.stdout.splitlines()
    assert checkout == r"C:\dev\tvshell"
    assert arguments.startswith("--bg --worktree mark-20261211-164215 ")
    assert '--name "tvshell mark 20261211-164215"' in arguments
    # unattended: no MCP servers, nobody to answer a question; the prompt follows `--`
    assert "--strict-mcp-config" in arguments
    assert "--disallowedTools AskUserQuestion -- " in arguments
    prompt = arguments.split(" -- ", 1)[1]
    assert prompt.startswith('"You are a fixer session, dispatched by the fix pass')
    assert prompt.endswith('"')
    assert MARK in prompt
    assert "resolved.txt" in prompt
    assert "--no-drill" in prompt
    # Regression (2026-12-11, devkit ledger ad134cbd): the tree is bare, and a bare `uv sync`
    # leaves out the `dev` extra pytest is in; the prompt names the command that installs it.
    assert "uv sync --all-extras --all-groups" in prompt
    # one argument: no quote inside it
    assert prompt[1:-1].count('"') == 0


def test_a_trailing_slash_on_either_path_changes_nothing(exe):
    plain = session(exe, r"C:\dev\devkit", MARK).stdout
    assert (
        session(exe, "C:\\dev\\devkit\\", MARK + "\\").stdout.splitlines()[0]
        == plain.splitlines()[0]
    )
    assert "mark-20261211-164215 " in session(exe, r"C:\dev\devkit", MARK + "\\").stdout


@pytest.mark.parametrize(("devkit", "mark"), [("", MARK), ("   ", MARK), (r"C:\dev\devkit", "")])
def test_no_devkit_or_no_mark_no_session(exe, devkit, mark):
    assert session(exe, devkit, mark).returncode == 1


@pytest.mark.parametrize("args", [(), ("a",), ("a", "b", "c")])
def test_mark_fix_session_usage(exe, args):
    assert run(exe, "mark-fix-session", *args).returncode == USAGE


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
