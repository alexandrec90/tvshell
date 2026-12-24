"""What the helper's last log line says closed it (``Helper.ClosedBy``).

The health check reads the tray menu's Exit as the person's own choice, so only that may be
logged as one. Run through the exe's ``closed-by`` mode, which prints the words.
"""

from __future__ import annotations

import subprocess

import pytest

from tvshell import health

pytestmark = pytest.mark.ci_e2e

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
COVERS = ("Helper.ClosedBy", "Helper.ClosedByCli", "mode:closed-by")

BAD_ARGUMENTS = 254


def run(exe, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "closed-by", *args], check=False, timeout=30, capture_output=True, text=True
    )


@pytest.mark.parametrize(
    ("reason", "chosen", "words"),
    [
        ("UserClosing", "menu", "Exit from the tray menu"),
        # Another program's WM_CLOSE carries the menu's own reason.
        ("UserClosing", "other", "not from the tray menu: UserClosing"),
        ("TaskManagerClosing", "other", "not from the tray menu: TaskManagerClosing"),
        ("WindowsShutDown", "other", "Windows is ending the session"),
        ("WindowsShutDown", "menu", "Windows is ending the session"),
    ],
)
def test_the_log_names_what_closed_the_helper(exe, reason, chosen, words):
    done = run(exe, reason, chosen)
    assert (done.returncode, done.stdout.strip()) == (0, words)


def test_the_health_check_reads_the_words_the_helper_writes(exe):
    words = run(exe, "UserClosing", "menu").stdout.strip()
    assert health.HELPER_EXIT == f"helper closing ({words})"


@pytest.mark.parametrize("args", [(), ("UserClosing",), ("Nonsense", "menu"), ("None", "x")])
def test_bad_arguments(exe, args):
    assert run(exe, *args).returncode == BAD_ARGUMENTS
