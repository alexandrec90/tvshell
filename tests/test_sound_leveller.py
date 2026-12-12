"""The speaker's two tray switches (``SoundLeveller`` in helper/TvShell.cs).

On 2026-12-11 the owner found music far louder than dialogue on Kodi's Pluto channels, and
asked for a tray icon to switch the fix on and off; on 2026-12-12, for the multiband
compressor and the broadband leveller to be switched apart. Equalizer APO's config
includes ``tvshell-<name>.txt`` for each, which holds the text of ``tvshell-<name>.on.txt``
when on and a comment when off. These tests run the built exe on a temporary directory
standing in for Equalizer APO's config folder, and read the result back from the files,
not from the exe's own answer alone.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

COVERS = (
    "SoundLeveller.Named",
    "SoundLeveller.IsOn",
    "SoundLeveller.State",
    "SoundLeveller.Set",
    "SoundLeveller.Toggle",
    "SoundLeveller.Tip",
    "SoundLeveller.Glyph",
    "SoundLeveller.TrayIcon",
    "SoundLeveller.Cli",
    "mode:leveller",
    "mode:multiband",
)

OFF, ON, NONE, NEITHER, BAD = 0, 1, 2, 3, 254
TEXT = 'VSTPlugin: Library "x.dll" ChunkData "AAAA"\r\nPreamp: 18 dB\r\n'


def run(exe: Path, *args: str) -> int:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), *args], check=False, timeout=60
    ).returncode


@pytest.fixture(params=["leveller", "multiband"])
def name(request) -> str:
    return request.param


@pytest.fixture
def apo(tmp_path: Path, name: str) -> Path:
    """Equalizer APO's config folder with this switch set up and off."""
    (tmp_path / f"tvshell-{name}.on.txt").write_text(TEXT, encoding="utf-8", newline="")
    (tmp_path / f"tvshell-{name}.txt").write_text("# off\n", encoding="utf-8")
    return tmp_path


def include(apo: Path, name: str) -> str:
    return (apo / f"tvshell-{name}.txt").read_text(encoding="utf-8")


def test_toggle_switches_it_on_and_off_in_the_file(exe, apo, name):
    assert run(exe, name, "state", str(apo)) == OFF
    assert run(exe, name, "toggle", str(apo)) == ON
    assert include(apo, name).replace("\r\n", "\n") == TEXT.replace("\r\n", "\n")
    assert run(exe, name, "toggle", str(apo)) == OFF
    assert "ChunkData" not in include(apo, name)
    assert include(apo, name).startswith("#")


def test_the_switches_are_apart(exe, tmp_path):
    # Turning one on touches only its own file.
    for n in ("leveller", "multiband"):
        (tmp_path / f"tvshell-{n}.on.txt").write_text(TEXT, encoding="utf-8", newline="")
        (tmp_path / f"tvshell-{n}.txt").write_text("# off\n", encoding="utf-8")
    assert run(exe, "multiband", "toggle", str(tmp_path)) == ON
    assert run(exe, "multiband", "state", str(tmp_path)) == ON
    assert run(exe, "leveller", "state", str(tmp_path)) == OFF
    assert include(tmp_path, "leveller") == "# off\n"


def test_set_is_idempotent(exe, apo, name):
    assert run(exe, name, "set", str(apo), "on") == ON
    assert run(exe, name, "set", str(apo), "on") == ON
    assert run(exe, name, "state", str(apo)) == ON
    assert run(exe, name, "set", str(apo), "off") == OFF
    assert run(exe, name, "state", str(apo)) == OFF


def test_a_missing_include_reads_as_off_and_toggles_on(exe, apo, name):
    (apo / f"tvshell-{name}.txt").unlink()
    assert run(exe, name, "state", str(apo)) == OFF
    assert run(exe, name, "toggle", str(apo)) == ON
    assert "ChunkData" in include(apo, name)


def test_not_set_up_means_no_switch(exe, tmp_path, name):
    # without the .on file the helper shows no icon, and toggling writes nothing
    assert run(exe, name, "state", str(tmp_path)) == NONE
    assert run(exe, name, "toggle", str(tmp_path)) == NONE
    assert run(exe, name, "set", str(tmp_path), "on") == NONE
    assert not (tmp_path / f"tvshell-{name}.txt").exists()


def test_an_unwritable_include_leaves_the_state_unchanged(exe, apo, name):
    (apo / f"tvshell-{name}.txt").unlink()
    (apo / f"tvshell-{name}.txt").mkdir()  # a directory cannot be written as a file
    assert run(exe, name, "toggle", str(apo)) == OFF


@pytest.mark.parametrize(
    ("inc", "on", "expected"),
    [
        (TEXT, TEXT, ON),
        (TEXT.replace("\r\n", "\n") + "\n\n", TEXT, ON),  # line endings and edges
        ("# off\n", TEXT, OFF),
        (TEXT + "Preamp: 3 dB\r\n", TEXT, OFF),  # edited by hand: not the switch's text
        ("", "", OFF),  # an empty text is never "on"
    ],
)
def test_is_on(exe, tmp_path, inc, on, expected):
    (tmp_path / "inc.txt").write_text(inc, encoding="utf-8", newline="")
    (tmp_path / "on.txt").write_text(on, encoding="utf-8", newline="")
    got = run(exe, "leveller", "is-on", str(tmp_path / "inc.txt"), str(tmp_path / "on.txt"))
    assert got == expected


@pytest.mark.parametrize(("state", "expected"), [("on", ON), ("off", OFF)])
def test_the_icon_shows_the_state(exe, name, state, expected):
    # on: a speaker in the switch's own colour (green leveller, blue multiband) with waves;
    # off: a grey one struck through; the tooltip names the switch and its state. NEITHER
    # means the drawing or the tooltip no longer says it.
    assert run(exe, name, "icon", state) == expected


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
def test_bad_arguments_are_an_error(exe, name, args):
    assert run(exe, name, *args) == BAD
