"""`checks/desk_media.py`: the measurement behind the `desk-media` acceptance check.

It must count a desk monitor in standby under something playing on the desk, and nothing else.
"""

import importlib.util
import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "desk_media.py"
spec = importlib.util.spec_from_file_location("desk_media_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
desk_media = importlib.util.module_from_spec(spec)
sys.modules["desk_media_check"] = desk_media
spec.loader.exec_module(desk_media)


@pytest.mark.parametrize(
    ("line", "readings"),
    [
        # fault, playing, standby, idle past the timeout
        ("power=4 timeout=600 idle=900 media=chrome", (1, 1, 1, 1)),
        ("power=1 timeout=600 idle=900 media=chrome", (0, 1, 0, 1)),
        ("power=4 timeout=600 idle=900 media=-", (0, 0, 1, 1)),
        ("power=1 timeout=600 idle=629 media=-", (0, 0, 0, 0)),
        ("power=-1 timeout=0 idle=900 media=-", (0, 0, 0, 0)),  # no answer, never times out
    ],
)
def test_measure(line, readings):
    assert tuple(desk_media.measure(line + "\r\n").values()) == readings


def test_an_older_helper_without_the_media_reading_is_not_read_as_a_pass():
    with pytest.raises(ValueError, match="not a desk-blank read line"):
        desk_media.measure("power=1 timeout=600 idle=3")


def test_the_check_bounds_what_the_script_prints():
    check = tomllib.loads((REPO / "checks" / "desk-media.toml").read_text(encoding="utf-8"))
    assert check["measure"] == {"standby_while_desk_media": {"max": 0}}
    assert "desk_media.py" in check["run"][0]
