"""Which input goes to which display (``FocusRules`` in helper/TvShell.cs).

The keyboard belongs to the desk display and the controller to the TV, but Windows has one
focus for every device. So the helper holds back a physical key press while the TV has
focus (and moves focus back to the desk), and a controller press moves focus to the TV
unless something there already has it. The cases run through the exe's ``focus-rule``
mode: exit 1 = yes, 0 = no, 254 = bad arguments.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.local

YES, NO, BAD = 1, 0, 254


def rule(exe: Path, *args: str) -> int:
    return subprocess.run([str(exe), "focus-rule", *args], check=False).returncode  # noqa: S603 - our own build


@pytest.mark.parametrize(
    ("process", "on_desk", "expected"),
    [
        ("steamwebhelper", "0", YES),  # Big Picture on the TV
        ("gameoverlayui64", "0", YES),  # Steam's in-game menu
        ("Steam", "0", YES),  # case-insensitive
        # regression: the Steam client on the desk display used to count as "on the TV",
        # so a controller press never moved focus to the TV while it was in front
        ("steamwebhelper", "1", NO),
        ("steam", "1", NO),
        ("chrome", "0", NO),  # not Steam
        ("", "0", NO),  # the focused window's process could not be read
    ],
)
def test_steam_on_tv(exe, process, on_desk, expected):
    assert rule(exe, "steam", process, on_desk) == expected


@pytest.mark.parametrize(
    ("enabled", "down", "injected", "on_tv", "expected"),
    [
        ("1", "1", "0", "1", YES),  # a typed key while the TV has focus is held back
        ("1", "1", "0", "0", NO),  # the desk has focus: typing works as normal
        ("1", "1", "1", "1", NO),  # Steam's on-screen keyboard and controller mappings
        ("1", "0", "0", "1", NO),  # a release passes, so no key is left stuck down
        ("0", "1", "0", "1", NO),  # switched off in the tray menu
    ],
)
def test_hold_key(exe, enabled, down, injected, on_tv, expected):
    assert rule(exe, "key", enabled, down, injected, on_tv) == expected


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["steam", "steam"],
        ["steam", "steam", "yes"],
        ["key", "1", "1", "0"],
        ["key", "1", "1", "0", "2"],
        ["nonsense", "1", "1"],
    ],
)
def test_bad_arguments(exe, args):
    assert rule(exe, *args) == BAD
