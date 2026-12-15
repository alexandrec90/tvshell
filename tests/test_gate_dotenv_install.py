"""The PR gate's dotenv-linter install survives GitHub's asset host refusing the download.

Regression, 2026-12-14: that host answered 403 to one runner through all six attempts, the
Lint job went red, and the fix pass reverted a change that had nothing to do with it. The
step's own script runs here in bash, with the programs it calls replaced by functions.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

GATE = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "pr-gate.yml"
# On Windows a bare "bash" can be WSL's launcher, which may have no distribution behind it.
GIT_BASH = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"

CARGO = 'cargo() { echo "cargo $*"; }\n'
SUDO = 'sudo() { echo "sudo $*"; }\n'


def install_script() -> str:
    """The `run: |` block of the gate's "Install dotenv-linter" step."""
    step = GATE.read_text(encoding="utf-8").split("- name: Install dotenv-linter\n", 1)[1]
    block = re.search(r"^ {8}run: \|\n((?: {10}.*\n)+)", step, re.MULTILINE)
    assert block, "the step has no run block"
    return textwrap.dedent(block.group(1))


def run_step(stubs: str) -> subprocess.CompletedProcess[str]:
    bash = str(GIT_BASH) if GIT_BASH.exists() else shutil.which("bash")
    assert bash, "no bash to run the gate's step with"
    script = f"RUNNER_TEMP=/runner\n{stubs}{install_script()}"
    return subprocess.run(  # noqa: S603 - this repository's own workflow step, all calls stubbed
        [bash, "-e", "-c", script], capture_output=True, text=True, check=False, timeout=30
    )


def test_a_download_that_works_is_unpacked_and_nothing_is_built():
    done = run_step("curl() { return 0; }\n" + CARGO + SUDO)
    assert done.returncode == 0, done.stderr
    assert "sudo tar -xzf /runner/dotenv-linter.tgz" in done.stdout
    assert "cargo" not in done.stdout


def test_a_refused_download_builds_the_same_version_from_crates_io():
    done = run_step("curl() { return 22; }\n" + CARGO + SUDO)
    assert done.returncode == 0, done.stderr
    assert "cargo install dotenv-linter --version 4.0.0 --locked" in done.stdout
    assert "sudo install /runner/dotenv-linter/bin/dotenv-linter /usr/local/bin" in done.stdout
    assert "releases/download/v4.0.0/" in install_script(), "both sources give one version"


def test_both_sources_failing_fails_the_step():
    # A skipped install would leave .env.example unchecked under a green job.
    done = run_step("curl() { return 22; }\ncargo() { return 101; }\n" + SUDO)
    assert done.returncode == 101
    assert "sudo" not in done.stdout
