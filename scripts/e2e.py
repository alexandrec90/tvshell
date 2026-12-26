#!/usr/bin/env python3
"""The end-to-end tiers: `local` on this workstation, `ci_e2e` on a hosted Windows runner.

The contract `.claude/rules/local-e2e.md` states, which devkit's nightly `devkit-local-e2e`
job runs in this checkout: exit 0 green, anything else red, each failure printed as a
`FAILED <id>` line. With no flag it runs the tests marked `local`, which need this PC and
its TV: the installed helper reads this PC's real displays. The runtime health check
(`tvshell/health.py`) is not here: devkit runs it every half hour as `scripts/health.py`,
so a crash on the TV is sent to a fixer once, not once from each.

`--ci` runs the tests marked `ci_e2e` instead, with the same contract: what needs only
Windows and the .NET Framework C# compiler a `windows-latest` runner has, which is every
test that builds or runs the helper (`helper/TvShell.cs`). `PR Gate`'s `E2E` job runs it on
the default branch with `DEVKIT_E2E` set, and it never installs anything. `addopts`
deselects both markers from every other run.

**A skip is a failure under the scheduler** (`DEVKIT_E2E` set, as CI sets it too): the
machine is the one the tests were written for, so nothing has a reason left to skip. By
hand a skip is listed and does not fail the run by itself.

**A run that executed nothing is red**, whoever ran it: a green from zero tests is a skip
reported as a pass.

**A fixture error is printed as `FAILED` too.** pytest's own line for one says `ERROR`,
and the failing id is what the fix pass groups by.

**It goes through `uv run --frozen --all-extras --all-groups`.** `--frozen` because the
pass requires this checkout free of tracked edits and `uv run` would otherwise be free to
rewrite `uv.lock`. The other two because pytest lives in the `dev` extra: in a tree with
no `.venv` yet, a bare `uv run` builds one without it and the run ends
`No module named pytest`.

**The scheduled run then installs the merged helper**, when the one on the TV is from any
other source. A deploy by hand comes from a branch, so it can put back a helper without
fixes another branch merged, and a merge by itself installs nothing: five merged changes
once sat uninstalled for a day while the crash one of them prevents kept happening.
Only in the checkout itself with `helper/` as on `origin/main`: never from a worktree, where a
fixer runs this same script on work in progress, and never under `--ci`.

Stdlib only, for `.claude/rules/task-scripts.md`'s reason: the caller may be the machine's
Python, not this project's. The junit report stays in `logs/e2e-junit.xml`.

Usage:
    python scripts/e2e.py                                           # the whole local tier
    python scripts/e2e.py --ci                                      # the whole CI tier
    python scripts/e2e.py --ci tests/test_deploy.py::test_helper_source_compiles
"""

from __future__ import annotations

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REPORT = REPO_ROOT / "logs" / "e2e-junit.xml"

# Spelled as devkit's `e2e-pass.ENV_FLAG` spells it.
ENV_FLAG = "DEVKIT_E2E"
MARKER = "local"
CI_MARKER = "ci_e2e"
CI_FLAG = "--ci"
# uv's switch for "run in the environment as it stands".
NO_SYNC = "UV_NO_SYNC"

PASSED = "passed"
FAILED = "failed"
SKIPPED = "skipped"

# Windows opens a console for a console program a window-less parent starts, so a nightly
# run would put one on the desktop. 0 everywhere else, and absent from `subprocess` there.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class Case:
    """One test from the junit report, named as pytest's summary names it."""

    ident: str
    outcome: str
    message: str = ""


def pytest_id(classname: str, name: str) -> str:
    """`tests.test_x.TestY` + `test_z` as `tests/test_x.py::TestY::test_z`. Pure.

    A collection error has no classname and holds the module as its name, which is
    already the best id there is.
    """
    parts = classname.split(".") if classname else []
    modules = [i for i, part in enumerate(parts) if part.startswith("test_")]
    if not modules:
        return name
    module = modules[0] + 1
    return "::".join(["/".join(parts[:module]) + ".py", *parts[module:], name])


def cases(report: Path) -> list[Case]:
    """Every case in a pytest junit report; unreadable is none, an empty run to `verdict`."""
    try:
        root = ET.parse(report).getroot()  # noqa: S314 - pytest's own report, written just now
    except (OSError, ET.ParseError):
        return []
    found = []
    for case in root.iter("testcase"):
        ident = pytest_id(case.get("classname", ""), case.get("name", "?"))
        ended = next((e for e in case if e.tag in ("failure", "error", "skipped")), None)
        if ended is None:
            found.append(Case(ident, PASSED))
        else:
            outcome = SKIPPED if ended.tag == SKIPPED else FAILED
            found.append(Case(ident, outcome, ended.get("message", "")))
    return found


def _first_line(message: str) -> str:
    return message.strip().splitlines()[0] if message.strip() else "no reason given"


def verdict(
    code: int, found: Sequence[Case], strict: bool, marker: str = MARKER
) -> tuple[int, list[str]]:
    """`(exit code, lines to print)` for pytest's `code` and the cases it reported. Pure."""
    skips = [case for case in found if case.outcome == SKIPPED]
    ran = [case for case in found if case.outcome != SKIPPED]
    lines = [f"FAILED {c.ident} - {_first_line(c.message)}" for c in ran if c.outcome == FAILED]
    word = "FAILED" if strict else "SKIPPED"
    lines += [f"{word} {c.ident} - skipped: {_first_line(c.message)}" for c in skips]
    if not ran:
        lines.append(f"e2e: no {marker} test executed, which is not a pass")
        return (code or 1), lines
    if strict and skips:
        lines.append(f"e2e: {len(skips)} test(s) skipped under the scheduled run")
        return (code or 1), lines
    return code, lines


def split_flag(argv: Sequence[str]) -> tuple[str, list[str]]:
    """`(marker, the remaining ids)` for this script's arguments. Pure."""
    named = [arg for arg in argv if arg != CI_FLAG]
    return (CI_MARKER if len(named) < len(argv) else MARKER), named


def pytest_argv(report: Path, named: Sequence[str] = (), marker: str = MARKER) -> list[str]:
    """The argv to run. Pure. `-m` comes after `addopts`, so it replaces their deselection."""
    return [
        "uv",
        "run",
        "--frozen",
        "--all-extras",
        "--all-groups",
        "python",
        "-m",
        "pytest",
        *(named or ["tests"]),
        "-m",
        marker,
        "--tb=short",
        "-q",
        "-rfE",
        # This tier must not rewrite the last-failed set `run-tests.py --changed` reads.
        "-p",
        "no:cacheprovider",
        f"--junitxml={report}",
    ]


def run_env(env: Mapping[str, str], root: Path) -> dict[str, str]:
    """The environment pytest runs in. Pure but for one `exists`.

    `UV_NO_SYNC` is dropped where `root` has no `.venv`. A session whose tree borrows its
    checkout's `.venv` carries it so `uv run` leaves that venv alone, and it reaches a run
    such a session starts in any other tree: there `uv run` made an empty `.venv` and
    installed nothing into it. A tree that has a `.venv`, borrowed or its own, keeps it.
    """
    out = {**env, "PYTHONUTF8": "1"}
    if not (root / ".venv").exists():
        out.pop(NO_SYNC, None)
    return out


# No display drill: the PC is idle, but someone may be watching the TV.
INSTALL_ARGV = [
    "uv",
    "run",
    "--frozen",
    "--all-extras",
    "--all-groups",
    "python",
    "-m",
    "tvshell.deploy",
    "--if-stale",
    "--no-drill",
    "--spare-try",
]


def installs_merged(
    root: Path,
    named: Sequence[str],
    strict: bool,
    runner: Callable[..., object],
    marker: str = MARKER,
) -> bool:
    """Whether this run is the nightly one, in the checkout itself, with the merged helper.

    A worktree's `.git` is a file, so a fixer's run on a branch never installs. The CI
    tier never does: a runner's checkout is a directory with `.git` in it too, and has
    no TV to install to.
    """
    if marker != MARKER or not strict or named or not (root / ".git").is_dir():
        return False
    diff = runner(
        ["git", "diff", "--quiet", "origin/main", "--", "helper"],
        cwd=root,
        capture_output=True,
        check=False,
        creationflags=NO_WINDOW,
    )
    return getattr(diff, "returncode", 1) == 0


def _printable(text: str) -> str:
    """ASCII, so a by-hand run on a cp1252 console cannot die printing a traceback."""
    return text.encode("ascii", "backslashreplace").decode("ascii")


def main(
    argv: list[str] | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    env: Mapping[str, str] = os.environ,
) -> int:
    marker, named = split_flag(sys.argv[1:] if argv is None else argv)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.unlink(missing_ok=True)
    # Captured and re-printed rather than inherited: a window-less child that captures
    # nothing writes to its hidden console, not to the pipe the pass reads.
    done = runner(
        pytest_argv(REPORT, named, marker),
        cwd=REPO_ROOT,
        env=run_env(env, REPO_ROOT),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        creationflags=NO_WINDOW,
    )
    print(_printable(done.stdout or ""), end="", flush=True)
    print(_printable(done.stderr or ""), end="", file=sys.stderr, flush=True)
    strict = bool(env.get(ENV_FLAG))
    code, lines = verdict(done.returncode, cases(REPORT), strict, marker)
    if installs_merged(REPO_ROOT, named, strict, runner, marker):
        deployed = runner(
            INSTALL_ARGV,
            cwd=REPO_ROOT,
            env=run_env(env, REPO_ROOT),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            creationflags=NO_WINDOW,
        )
        print(_printable((deployed.stdout or "") + (deployed.stderr or "")), end="", flush=True)
        if deployed.returncode:
            code = code or 1
            lines.append(
                "FAILED tvshell/deploy.py::install_merged - the merged helper's deploy is red"
            )
    for line in lines:
        print(_printable(line), flush=True)
    print(f"e2e: report in {REPORT.relative_to(REPO_ROOT).as_posix()}", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
