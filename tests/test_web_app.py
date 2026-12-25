"""The web apps the helper opens in their own Chrome (``WebApp`` in helper/TvShell.cs).

Run through the exe's ``web-app`` mode, which prints one app's name, profile folder, address
and whether the helper turns the controller into keys for it.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tvshell import tiles

COVERS = ("WebApp.ForMode", "WebApp.Cli", "mode:web-app")


def web_app(exe: Path, *args: str) -> tuple[int, str]:
    run = subprocess.run(  # noqa: S603 - our own build
        [str(exe), "web-app", *args], check=False, capture_output=True, text=True
    )
    return run.returncode, run.stdout.strip()


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        # Steam Input drives YouTube, so keys from the helper as well would land twice.
        ("youtube", "YouTube|yt-profile|https://www.youtube.com/tv|no keys|"),
        # Regression (2026-12-25): on Tubi's Android TV address every film was a blank screen, and
        # on this one Esc does nothing in the player, so B is Backspace. Chrome's question about
        # access to this device took every key until it was refused outright.
        (
            "tubi",
            "Tubi|tubi-profile|https://ott-vizio.tubitv.com/|back 08|--deny-permission-prompts",
        ),
    ],
)
def test_web_app(exe, mode, expected):
    assert web_app(exe, mode) == (0, expected)


def test_no_two_web_apps_share_a_profile(exe):
    # The profile on Chrome's command line is what tells one app's browser from another's.
    modes = [spec[2] for spec in tiles.TILE_SPECS if spec[1] == tiles.CHROME_EXE]
    profiles = [web_app(exe, mode)[1].split("|")[1] for mode in modes]
    assert len(set(profiles)) == len(modes) == 2


def test_unknown_mode_is_no_web_app(exe):
    assert web_app(exe, "kodi") == (2, "")


def test_without_a_mode_is_an_error(exe):
    assert web_app(exe) == (254, "")
