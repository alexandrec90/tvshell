import pytest

from tvshell import speaker

GUID = speaker.GUID

# The file as it stood on 2026-12-11, chain written inline by hand.
LIVE_20261211 = f"""\
# Offline test bench: only Benchmark.exe --devicename TestBench reaches this section.
Device: TestBench
Include: bench.txt

# Live: Bose Revolve II SoundLink
Device: {GUID}
# Tuned for Bose Revolve: less bass, clearer voices
Preamp: -4 dB
Filter: ON LSC Fc 150 Hz Gain -6 dB
Filter: ON PK Fc 2500 Hz Gain 3 dB Q 1.0
VSTPlugin: Library "C:\\Program Files\\VSTPlugins\\ReaPlugs\\reaxcomp-standalone.dll" ChunkData "x"
Preamp: 18 dB
VSTPlugin: Library "C:\\Program Files\\EqualizerAPO\\config\\VSTPlugins\\LoudMax64.dll" Thresh 1.0 Output 0.97
"""

OFF = "# multiband off (TvShell tray). On: the text of tvshell-multiband.on.txt.\r\n"


def test_the_compressor_is_the_setting_the_owner_approved():
    # 2026-12-11: ReaXcomp (its chunk), +22 dB, LoudMax as the ceiling over that gain. The
    # broadband ReaComp leveller was removed at the owner's word on 2026-12-12.
    lines = speaker.MULTIBAND.splitlines()
    assert "reaxcomp-standalone.dll" in lines[0]
    assert speaker.REAXCOMP_CHUNK in lines[0]
    assert lines[1] == "Preamp: 22 dB"
    assert "LoudMax64.dll" in lines[-1], "the makeup gain would clip without the ceiling"
    assert "reacomp-standalone" not in speaker.MULTIBAND


def test_the_section_is_the_tone_then_the_switchable_compressor():
    lines = speaker.CHAIN.splitlines()
    assert lines[-1] == f"Include: {speaker.INCLUDE}"
    assert "Filter: ON LSC Fc 150 Hz Gain -6 dB" in lines
    assert "VSTPlugin" not in speaker.CHAIN, "the compressor lives in the include, to be off"
    assert sum(line.startswith("Include:") for line in lines) == 1


def test_the_files_are_named_as_the_helper_names_them():
    # SoundLeveller in helper/TvShell.cs reads these two names.
    assert (speaker.INCLUDE, speaker.MULTIBAND_ON) == (
        "tvshell-multiband.txt",
        "tvshell-multiband.on.txt",
    )


@pytest.mark.parametrize(
    ("include", "off"),
    [
        (None, False),  # never switched: on
        (OFF, True),
        ("\n  # off\n\n", True),
        ("", True),
        (speaker.MULTIBAND, False),
        ("Preamp: 18 dB\n", False),  # an older chain is still on
    ],
)
def test_switched_off(include, off):
    assert speaker.switched_off(include) is off


def test_section_reads_the_device_lines_only():
    assert speaker.section(LIVE_20261211, "TestBench") == "Include: bench.txt"
    live = speaker.section(LIVE_20261211)
    assert live is not None
    assert live.splitlines()[0] == "# Tuned for Bose Revolve: less bass, clearer voices"
    assert "Include" not in live
    assert speaker.section("Preamp: 0 dB\n") is None


def test_with_chain_replaces_the_section_and_keeps_the_rest():
    new = speaker.with_chain(LIVE_20261211, "Preamp: 1 dB")
    assert speaker.section(new) == "Preamp: 1 dB"
    assert speaker.section(new, "TestBench") == "Include: bench.txt"
    assert new.startswith("# Offline test bench")
    assert "# Live: Bose Revolve II SoundLink\n" in new
    assert speaker.with_chain(new, "Preamp: 1 dB") == new


def test_with_chain_keeps_the_heading_of_a_section_after_it():
    text = f"Device: {GUID}\nPreamp: 18 dB\n\n# the bench\nDevice: TestBench\nPreamp: 0 dB\n"
    assert speaker.with_chain(text, "Preamp: 1 dB") == (
        f"Device: {GUID}\nPreamp: 1 dB\n\n# the bench\nDevice: TestBench\nPreamp: 0 dB\n"
    )


def test_with_chain_appends_a_missing_section():
    assert speaker.with_chain("Preamp: 0 dB\n", "Preamp: 1 dB") == (
        f"Preamp: 0 dB\n\nDevice: {GUID}\nPreamp: 1 dB\n"
    )
    assert speaker.with_chain("", "Preamp: 1 dB") == f"Device: {GUID}\nPreamp: 1 dB\n"


def test_ensure_writes_once_with_windows_line_endings(tmp_path):
    config = tmp_path / "config.txt"
    config.write_bytes(LIVE_20261211.replace("\n", "\r\n").encode())
    assert speaker.ensure(config) is True
    raw = config.read_bytes()
    assert b"\r\n" in raw
    assert b"\r\r" not in raw
    assert b"\n" not in raw.replace(b"\r\n", b"")
    assert speaker.section(config.read_text(encoding="utf-8")) == speaker.CHAIN
    for name in (speaker.MULTIBAND_ON, speaker.INCLUDE):
        written = (tmp_path / name).read_bytes()
        assert written == (speaker.MULTIBAND + "\n").replace("\n", "\r\n").encode(), name
    assert speaker.ensure(config) is False
    assert config.read_bytes() == raw


def test_ensure_keeps_the_compressor_off_when_the_owner_switched_it_off(tmp_path):
    # The tray writes a comment into the include; a deploy must not turn it back on.
    config = tmp_path / "config.txt"
    config.write_text(LIVE_20261211, encoding="utf-8")
    speaker.ensure(config)
    (tmp_path / speaker.INCLUDE).write_bytes(OFF.encode())
    assert speaker.ensure(config) is False
    assert (tmp_path / speaker.INCLUDE).read_bytes() == OFF.encode()


def test_ensure_refreshes_a_compressor_left_on(tmp_path):
    # On with an older chain: the deploy's chain replaces it, in both files.
    config = tmp_path / "config.txt"
    config.write_text(LIVE_20261211, encoding="utf-8")
    (tmp_path / speaker.MULTIBAND_ON).write_text("Preamp: 18 dB\n", encoding="utf-8")
    (tmp_path / speaker.INCLUDE).write_text("Preamp: 18 dB\n", encoding="utf-8")
    assert speaker.ensure(config) is True
    for name in (speaker.MULTIBAND_ON, speaker.INCLUDE):
        assert (tmp_path / name).read_text(encoding="utf-8") == speaker.MULTIBAND + "\n"


def test_ensure_deletes_the_removed_leveller(tmp_path):
    # The broadband leveller's include and on-text, from before 2026-12-12, go; the
    # compressor's own state is kept.
    config = tmp_path / "config.txt"
    config.write_text(LIVE_20261211, encoding="utf-8")
    for name in speaker.RETIRED:
        (tmp_path / name).write_text("Preamp: 28 dB\n", encoding="utf-8")
    (tmp_path / speaker.INCLUDE).write_bytes(OFF.encode())
    assert speaker.ensure(config) is True
    assert not any((tmp_path / name).exists() for name in speaker.RETIRED)
    assert (tmp_path / speaker.INCLUDE).read_bytes() == OFF.encode()
    assert "tvshell-leveller" not in config.read_text(encoding="utf-8")


def test_ensure_without_equalizer_apo(tmp_path):
    assert speaker.ensure(tmp_path / "missing.txt") is None


def test_ensure_defaults_to_the_installed_config(monkeypatch, tmp_path):
    config = tmp_path / "config.txt"
    config.write_text("", encoding="utf-8")
    monkeypatch.setattr(speaker, "CONFIG", config)
    assert speaker.ensure() is True
    assert speaker.section(config.read_text(encoding="utf-8")) == speaker.CHAIN


def test_main_show_and_ensure(tmp_path, capsys):
    config = tmp_path / "config.txt"
    assert speaker.main(["show", "--config", str(config)]) == 1
    assert speaker.main(["ensure", "--config", str(config)]) == 1
    config.write_text(LIVE_20261211, encoding="utf-8")
    assert speaker.main(["ensure", "--config", str(config)]) == 0
    assert speaker.main(["ensure", "--config", str(config)]) == 0
    assert speaker.main(["show", "--config", str(config)]) == 0
    out = capsys.readouterr().out
    assert "speaker chain: written" in out
    assert "speaker chain: as it was" in out
    assert speaker.CHAIN in out


def test_main_switch_prints_the_tray_switch_for_the_check(tmp_path, capsys):
    # checks/speaker-levels.toml's owner_switch: off from the tray is on = 0, so the
    # check is not red while the owner has the compressor off on purpose.
    config = tmp_path / "config.txt"
    assert speaker.main(["switch", "--config", str(config)]) == 1
    assert "on =" not in capsys.readouterr().out, "no Equalizer APO is no reading"
    config.write_text(LIVE_20261211, encoding="utf-8")
    assert speaker.main(["switch", "--config", str(config)]) == 0
    assert capsys.readouterr().out == "on = 1\n", "no include yet reads as on"
    speaker.ensure(config)
    assert speaker.main(["switch", "--config", str(config)]) == 0
    assert capsys.readouterr().out == "on = 1\n"
    (tmp_path / speaker.INCLUDE).write_text(OFF, encoding="utf-8")
    assert speaker.main(["switch", "--config", str(config)]) == 0
    assert capsys.readouterr().out == "on = 0\n"


def test_switch_reads_the_include_beside_the_config_it_is_given(tmp_path, capsys):
    config = tmp_path / "config.txt"
    config.write_text("", encoding="utf-8")
    (tmp_path / speaker.INCLUDE).write_text(speaker.MULTIBAND + "\n", encoding="utf-8")
    assert speaker.switch(config) == 0
    assert capsys.readouterr().out == "on = 1\n"
