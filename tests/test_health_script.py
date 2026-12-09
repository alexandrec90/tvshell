"""`scripts/health.py`: devkit's runtime health contract, run every half hour on this PC.

Exit 0 healthy, anything else not; a `FAILED <id>` line per problem; the window cut at
`DEVKIT_HEALTH_SINCE`; `logs/runtime-health.json` in the tree; a PC that never ran the
helper is healthy. Run as devkit runs it: the machine's Python in isolated mode, from a
tree of its own, so nothing but the script itself puts `tvshell` on the path.
"""

import datetime as dt
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from tvshell import health

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "health.py"
spec = importlib.util.spec_from_file_location("health_script", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
health_script = importlib.util.module_from_spec(spec)
sys.modules["health_script"] = health_script
spec.loader.exec_module(health_script)


def detached_tree(tmp_path: Path) -> Path:
    """A copy of what the job's detached tree holds that the script needs."""
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, tree / "scripts" / "health.py")
    shutil.copytree(
        REPO / "tvshell", tree / "tvshell", ignore=shutil.ignore_patterns("__pycache__")
    )
    return tree


def run_as_devkit(tmp_path: Path, since: str = "") -> tuple[subprocess.CompletedProcess[str], Path]:
    tree, home = detached_tree(tmp_path), tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "DEVKIT_HEALTH_SINCE")}
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        LOCALAPPDATA=str(home / "local"),
        APPDATA=str(home / "roaming"),
        DEVKIT_HEALTH="1",
    )
    if since:
        env["DEVKIT_HEALTH_SINCE"] = since
    done = subprocess.run(
        [sys.executable, "-I", "scripts/health.py"],
        cwd=tree,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    return done, tree / "logs" / "runtime-health.json"


def test_a_pc_that_never_ran_the_helper_is_healthy(tmp_path):
    done, artifact = run_as_devkit(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "FAILED" not in done.stdout
    body = json.loads(artifact.read_text(encoding="utf-8"))
    assert body["findings"] == []
    assert [n["kind"] for n in body["notes"]] == ["not-run-here"]


def test_the_window_opens_at_devkit_health_since(tmp_path):
    since = (dt.datetime.now() - dt.timedelta(hours=1)).replace(microsecond=0)
    done, artifact = run_as_devkit(tmp_path, since.isoformat())
    assert done.returncode == 0, done.stdout + done.stderr
    body = json.loads(artifact.read_text(encoding="utf-8"))
    assert body["since"] == since.strftime(health.STAMP)


def test_exit_code_and_failed_lines_follow_the_findings(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(health, "ARTIFACT", tmp_path / "runtime-health.json")
    monkeypatch.delenv("DEVKIT_HEALTH_SINCE", raising=False)
    monkeypatch.setattr(health, "check", lambda cut=None: health.Report("a", "b", []))
    assert health_script.main([]) == 0
    assert "FAILED" not in capsys.readouterr().out

    found = [
        health.Finding("crash", "t1", "kodi.exe crashed", where="kodi.exe/x.dll/0xc0000005"),
        health.Finding("crash", "t2", "kodi.exe crashed", where="kodi.exe/x.dll/0xc0000005"),
        health.Finding("helper-down", "t3", "not running", where="helper/tray"),
    ]
    monkeypatch.setattr(health, "check", lambda cut=None: health.Report("a", "b", found))
    assert health_script.main([]) == 1
    failed = [line for line in capsys.readouterr().out.splitlines() if line.startswith("FAILED")]
    assert failed == [
        "FAILED health::crash::kodi.exe/x.dll/0xc0000005 - kodi.exe crashed (last at t1)",
        "FAILED health::helper-down::helper/tray - not running (last at t3)",
    ]
    assert (tmp_path / "runtime-health.json").exists()


def test_it_hands_devkit_health_since_to_the_check(monkeypatch, tmp_path):
    monkeypatch.setattr(health, "ARTIFACT", tmp_path / "runtime-health.json")
    monkeypatch.setenv("DEVKIT_HEALTH_SINCE", "2026-11-21T10:00:00")
    seen = []
    monkeypatch.setattr(
        health, "check", lambda cut=None: seen.append(cut) or health.Report("a", "b", [])
    )
    assert health_script.main([]) == 0
    assert seen == [dt.datetime(2026, 11, 21, 10, 0)]
