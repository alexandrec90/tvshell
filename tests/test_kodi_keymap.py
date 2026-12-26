"""The keymap that takes the right stick off Kodi's volume (``tvshell.kodi_keymap``)."""

from __future__ import annotations

from pathlib import Path

from tvshell import kodi_keymap


def test_ensure_writes_it_once_and_leaves_the_owners_own(tmp_path):
    keymaps = tmp_path / "keymaps"
    keymaps.mkdir()
    (keymaps / "joystick.xml").write_text("<keymap/>", encoding="utf-8")
    assert kodi_keymap.ensure(tmp_path) is True
    assert kodi_keymap.ensure(tmp_path) is False
    assert (keymaps / kodi_keymap.NAME).read_text(encoding="utf-8") == kodi_keymap.KEYMAP
    assert (keymaps / "joystick.xml").read_text(encoding="utf-8") == "<keymap/>"


def test_ensure_puts_a_changed_one_back(tmp_path):
    kodi_keymap.ensure(tmp_path)
    (tmp_path / "keymaps" / kodi_keymap.NAME).write_text("<keymap/>", encoding="utf-8")
    assert kodi_keymap.ensure(tmp_path) is True


def test_ensure_without_kodi_makes_nothing(tmp_path):
    assert kodi_keymap.ensure(tmp_path / "Kodi") is None
    assert not (tmp_path / "Kodi").exists()


def test_default_profile(monkeypatch):
    monkeypatch.setenv("APPDATA", "roaming")
    assert kodi_keymap.default_profile() == Path("roaming/Kodi/userdata")
