"""The sound leveller's tray switch (``SoundLeveller`` in helper/TvShell.cs).

On 2026-12-11 the owner found music far louder than dialogue on Kodi's Pluto channels, and
asked for a tray icon to switch the fix on and off. The fix is a multiband compressor in
Equalizer APO; its config includes ``tvshell-leveller.txt``, which holds the text of
``tvshell-leveller.on.txt`` when on and a comment when off. These tests run the built exe
on a temporary directory standing in for Equalizer APO's config folder, and read the
result back from the files, not from the exe's own answer alone.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

COVERS = (
    "SoundLeveller.IsOn",
    "SoundLeveller.State",
    "SoundLeveller.Set",
    "SoundLeveller.Toggle",
    "SoundLeveller.Tip",
    "SoundLeveller.Glyph",
    "SoundLeveller.TrayIcon",
    "SoundLeveller.Cli",
    "mode:leveller",
)

OFF, ON, NONE, NEITHER, BAD = 0, 1, 2, 3, 254
LEVELLER = 'VSTPlugin: Library "x.dll" ChunkData "AAAA"\r\nPreamp: 18 dB\r\n'


def leveller(exe: Path, *args: str) -> int:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "leveller", *args], check=False, timeout=60
    ).returncode


@pytest.fixture
def apo(tmp_path: Path) -> Path:
    """Equalizer APO's config folder with the leveller set up and switched off."""
    (tmp_path / "tvshell-leveller.on.txt").write_text(LEVELLER, encoding="utf-8", newline="")
    (tmp_path / "tvshell-leveller.txt").write_text("# off\n", encoding="utf-8")
    return tmp_path


def include(apo: Path) -> str:
    return (apo / "tvshell-leveller.txt").read_text(encoding="utf-8")


def test_toggle_switches_it_on_and_off_in_the_file(exe, apo):
    assert leveller(exe, "state", str(apo)) == OFF
    assert leveller(exe, "toggle", str(apo)) == ON
    assert include(apo).replace("\r\n", "\n") == LEVELLER.replace("\r\n", "\n")
    assert leveller(exe, "toggle", str(apo)) == OFF
    assert "ChunkData" not in include(apo)
    assert include(apo).startswith("#")


def test_set_is_idempotent(exe, apo):
    assert leveller(exe, "set", str(apo), "on") == ON
    assert leveller(exe, "set", str(apo), "on") == ON
    assert leveller(exe, "state", str(apo)) == ON
    assert leveller(exe, "set", str(apo), "off") == OFF
    assert leveller(exe, "state", str(apo)) == OFF


def test_a_missing_include_reads_as_off_and_toggles_on(exe, apo):
    (apo / "tvshell-leveller.txt").unlink()
    assert leveller(exe, "state", str(apo)) == OFF
    assert leveller(exe, "toggle", str(apo)) == ON
    assert "ChunkData" in include(apo)


def test_no_leveller_set_up_means_no_switch(exe, tmp_path):
    # without the .on file the helper shows no icon, and toggling writes nothing
    assert leveller(exe, "state", str(tmp_path)) == NONE
    assert leveller(exe, "toggle", str(tmp_path)) == NONE
    assert leveller(exe, "set", str(tmp_path), "on") == NONE
    assert not (tmp_path / "tvshell-leveller.txt").exists()


def test_an_unwritable_include_leaves_the_state_unchanged(exe, apo):
    (apo / "tvshell-leveller.txt").unlink()
    (apo / "tvshell-leveller.txt").mkdir()  # a directory cannot be written as a file
    assert leveller(exe, "toggle", str(apo)) == OFF


@pytest.mark.parametrize(
    ("inc", "on", "expected"),
    [
        (LEVELLER, LEVELLER, ON),
        (LEVELLER.replace("\r\n", "\n") + "\n\n", LEVELLER, ON),  # line endings and edges
        ("# off\n", LEVELLER, OFF),
        (LEVELLER + "Preamp: 3 dB\r\n", LEVELLER, OFF),  # edited by hand: not the leveller
        ("", "", OFF),  # an empty leveller is never "on"
    ],
)
def test_is_on(exe, tmp_path, inc, on, expected):
    (tmp_path / "inc.txt").write_text(inc, encoding="utf-8", newline="")
    (tmp_path / "on.txt").write_text(on, encoding="utf-8", newline="")
    assert leveller(exe, "is-on", str(tmp_path / "inc.txt"), str(tmp_path / "on.txt")) == expected


@pytest.mark.parametrize(("state", "expected"), [("on", ON), ("off", OFF)])
def test_the_icon_shows_the_state(exe, state, expected):
    # on: a green speaker with waves; off: a grey one struck through; the tooltip names the
    # state. NEITHER means the drawing or the tooltip no longer says it.
    assert leveller(exe, "icon", state) == expected


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["state"],
        ["toggle"],
        ["set", "x"],
        ["set", "x", "maybe"],
        ["icon"],
        ["icon", "x"],
        ["is-on", "a"],
        ["flip", "x"],
    ],
)
def test_bad_arguments_are_an_error(exe, args):
    assert leveller(exe, *args) == BAD
