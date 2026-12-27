"""Fixtures shared by the ``local`` tests that drive the compiled helper."""

from __future__ import annotations

from pathlib import Path

import pytest

from tvshell import deploy


@pytest.fixture(scope="session")
def exe(tmp_path_factory) -> Path:
    """The helper built from helper/TvShell.cs into a temporary directory (once per run)."""
    if deploy.find_csc() is None:
        pytest.fail("the .NET Framework C# compiler is not on this PC")
    out = tmp_path_factory.mktemp("tvshell")
    (out / "logs").mkdir()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(deploy, "REPO", out)  # the build log goes under REPO/logs
        deploy.build(out / "TvShell.exe")
    return out / "TvShell.exe"
