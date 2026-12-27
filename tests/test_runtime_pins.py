"""Every place that names the Python runtime names the one `.devkit.toml` pins."""

# run-tests: reads .devkit.toml
# run-tests: reads .github/

import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ACTION = REPO / ".github" / "actions" / "setup-python-env" / "action.yml"
LITERAL_PIN = re.compile(r"""^\s*python-version:\s*["']?(\d[\d.]*)""", re.MULTILINE)


def _pinned() -> str:
    manifest = tomllib.loads((REPO / ".devkit.toml").read_text(encoding="utf-8"))
    return manifest["python"]["version"]


def test_every_workflow_installs_the_pinned_python() -> None:
    found = {
        path.name: set(LITERAL_PIN.findall(path.read_text(encoding="utf-8")))
        for path in sorted((REPO / ".github" / "workflows").glob("*.yml"))
    }
    pins = {name: versions for name, versions in found.items() if versions}
    assert {"nightly.yml", "pr-gate.yml"} <= pins.keys()
    assert pins == {key: {_pinned()} for key in pins}


def test_the_setup_action_defaults_to_the_pinned_python() -> None:
    default = re.search(r'^    default: "([\d.]+)"', ACTION.read_text(encoding="utf-8"), re.M)
    assert default is not None
    assert default.group(1) == _pinned()


def test_dependabot_moves_the_hook_revs_but_not_devkits() -> None:
    text = (REPO / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    entries = text.split("- package-ecosystem: ")[1:]
    hooks = [entry for entry in entries if entry.startswith("pre-commit\n")]
    assert len(hooks) == 1
    assert '- dependency-name: "*devkit*"' in hooks[0]
