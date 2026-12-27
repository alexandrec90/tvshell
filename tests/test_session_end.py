"""Steam closed before Windows closes programs (``SessionEnd``).

Run through the exe's ``session-end`` mode: it sends a real window the messages Windows sends
at a shutdown, with a stand-in for Steam behind the same registry value and event, never the
real one. Each event prints ``<event>:<reply to Windows>:<ending>:<Steam up>``.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci_e2e

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
COVERS = (
    "SessionEnd.Any",
    "SessionEnd.Ask",
    "SessionEnd.Cli",
    "SessionEnd.CloseSteam",
    "SessionEnd.EndOthers",
    "SessionEnd.GoFirst",
    "SessionEnd.On",
    "SessionEnd.Plan",
    "SessionEnd.Waiting",
    "SessionEnd.Withdraw",
    "mode:session-end",
)

BAD_ARGUMENTS = 254


def run(exe, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "session-end", *args], check=False, timeout=30, capture_output=True, text=True
    )


def said(exe, *args: str) -> list[str]:
    done = run(exe, *args)
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


# The last word is a real process standing in for a program that never closes by itself
# (``SessionEnd.never``), as the 2026-12-26 shutdown stood 10 s on EdgeGameAssist.exe.


def test_steam_is_gone_before_windows_gets_its_answer(exe):
    assert said(exe, "closes", "query", "end") == [
        "level:0x3FF",  # ahead of Steam, which has every program's default of 0x280
        "query:1:ending:up",  # the shutdown is agreed to, and Steam not touched yet
        "end:0:ending:gone",
        "took:shutdown",
        "left:no",
        "other:gone",
    ]


def test_a_shutdown_called_off_leaves_every_program_running(exe):
    assert said(exe, "closes", "query", "cancel")[1:] == [
        "query:1:ending:up",
        "cancel:0:running:up",
        "took:",
        "left:no",
        "other:up",
    ]


@pytest.mark.parametrize(("steam", "took"), [("stuck", "took:shutdown"), ("deaf", "took:")])
def test_a_steam_that_does_not_close_is_given_up_on(exe, steam, took):
    # Nothing left for the next Steam to read: it would close as it started.
    assert said(exe, steam, "query", "end")[2:] == [
        "end:0:ending:up",
        took,
        "left:no",
        "other:gone",
    ]


def test_without_steam_the_program_that_never_closes_is_still_ended(exe):
    assert said(exe, "absent", "query", "end")[2:] == [
        "end:0:ending:gone",
        "took:",
        "left:no",
        "other:gone",
    ]


def test_an_installer_closing_programs_leaves_them_all_alone(exe):
    assert said(exe, "closes", "closeapp-query", "closeapp-end")[1:] == [
        "closeapp-query:1:running:up",
        "closeapp-end:0:running:up",
        "took:",
        "left:no",
        "other:up",
    ]


@pytest.mark.parametrize("args", [(), ("closes",), ("nonsense", "end"), ("closes", "explode")])
def test_bad_arguments(exe, args):
    assert run(exe, *args).returncode == BAD_ARGUMENTS


def test_the_tray_helper_is_wired_to_it():
    # The mode has its own window; the helper's own lines are read here instead.
    source = (Path(__file__).parent.parent / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    assert re.search(r"SessionEnd\.GoFirst\(\);\s+Application\.EnableVisualStyles", source)
    assert re.search(r"void Tick\(\) \{\s+//[^\n]*\s+if \(SessionEnd\.Ending\) return;", source)
    assert "SessionEnd.On(Handle, m.Msg, m.WParam, m.LParam);   // Steam closed" in source
