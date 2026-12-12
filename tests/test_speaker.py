import math
import re

import pytest

from tvshell import speaker

GUID = speaker.GUID

# The file as it stood on 2026-12-11 when the check measured 37 dB, then 27.6 dB, out for
# 37 dB in: the speaker's section had ReaXcomp and LoudMax and no broadband leveller.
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

REACOMP = re.compile(r'reacomp-standalone\.dll" Thresh ([\d.]+) Ratio ([\d.]+)')


def leveller(chain: str) -> tuple[float, float] | None:
    """The broadband compressor's threshold (dB RMS) and ratio, as ReaComp reads them."""
    found = REACOMP.search(chain)
    if not found:
        return None
    thresh, ratio = (float(v) for v in found.groups())
    return 20 * math.log10(thresh), 1 + 100 * ratio


def test_the_chain_brings_quiet_and_loud_within_the_owners_16_db():
    # Regression: the -40 and -3 dBFS steps came out 37 dB apart. ReaXcomp presses only
    # some bands and LoudMax only the peaks, so a steady loud tone was not brought down.
    assert leveller(speaker.section(LIVE_20261211) or "") is None
    found = leveller(speaker.LEVELLER)
    assert found, "no broadband leveller in the speaker's chain"
    threshold, ratio = found
    # After the tone EQ and ReaXcomp the quiet step reaches ReaComp at -48 dBFS peak,
    # -51 dB RMS, and the loud one 27.6 dB above it (measured through Benchmark.exe).
    assert speaker.static_gap(27.6, -51, threshold, ratio) <= 16 - 3, "with 3 dB to spare"


def test_the_chain_ends_on_the_ceiling():
    # The makeup gain lifts the compressor's attack transient past 0 dBFS without it.
    last = speaker.LEVELLER.splitlines()[-1]
    assert "LoudMax64.dll" in last
    assert "Preamp: 28 dB" in speaker.LEVELLER


def test_the_section_is_the_tone_then_the_two_switchable_compressors():
    lines = speaker.CHAIN.splitlines()
    assert lines[-2:] == [f"Include: {speaker.MULTIBAND_INCLUDE}", f"Include: {speaker.INCLUDE}"]
    assert "Filter: ON LSC Fc 150 Hz Gain -6 dB" in lines
    assert "VSTPlugin" not in speaker.CHAIN, "the compressors live in the includes, to be off"


def test_each_switch_holds_one_compressor():
    # The owner asked (2026-12-12) to switch the multiband one apart from the leveller.
    assert "reaxcomp" in speaker.MULTIBAND
    assert "reacomp-standalone" not in speaker.MULTIBAND
    assert "reaxcomp" not in speaker.LEVELLER
    assert [s[0] for s in speaker.SWITCHES] == [speaker.MULTIBAND_INCLUDE, speaker.INCLUDE]


@pytest.mark.parametrize("name", ["multiband", "leveller"])
def test_the_files_are_named_as_the_helper_names_them(name):
    # SoundLeveller in helper/TvShell.cs reads tvshell-<name>.txt and tvshell-<name>.on.txt.
    assert (f"tvshell-{name}.txt", f"tvshell-{name}.on.txt") in [s[:2] for s in speaker.SWITCHES]


@pytest.mark.parametrize(
    ("include", "off"),
    [
        (None, False),  # never switched: on
        ("# Leveller off (TvShell tray). On: the text of tvshell-leveller.on.txt.\r\n", True),
        ("\n  # off\n\n", True),
        ("", True),
        (speaker.LEVELLER, False),
        ("Preamp: 18 dB\n", False),  # an older chain is still on
    ],
)
def test_switched_off(include, off):
    assert speaker.switched_off(include) is off


@pytest.mark.parametrize(("db", "value"), [(-40, 0.01), (-20, 0.1), (0, 1.0), (-45, 0.0056)])
def test_reacomp_threshold_is_the_amplitude(db, value):
    assert speaker.reacomp_threshold(db) == value


@pytest.mark.parametrize(("ratio", "value"), [(1, 0.0), (2, 0.01), (3, 0.02), (4, 0.03)])
def test_reacomp_ratio(ratio, value):
    assert speaker.reacomp_ratio(ratio) == value


def test_reacomp_ratio_refuses_expansion():
    with pytest.raises(ValueError, match="expands"):
        speaker.reacomp_ratio(0.5)


@pytest.mark.parametrize(
    ("quiet", "threshold", "ratio", "gap"),
    [
        (-40, -60, 1, 37),  # 1:1 changes nothing
        (-40, 0, 4, 37),  # nothing reaches the threshold
        (-40, -40, 4, 9.25),  # all of it above: divided by the ratio
        (-50, -40, 2, 23.5),  # 10 dB below, 27 above
    ],
)
def test_static_gap(quiet, threshold, ratio, gap):
    assert speaker.static_gap(37, quiet, threshold, ratio) == pytest.approx(gap)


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
    for include, on_file, text in speaker.SWITCHES:
        for name in (on_file, include):
            written = (tmp_path / name).read_bytes()
            assert written == (text + "\n").replace("\n", "\r\n").encode(), name
    assert speaker.ensure(config) is False
    assert config.read_bytes() == raw


def test_ensure_keeps_the_leveller_off_when_the_owner_switched_it_off(tmp_path):
    # The tray icon writes a comment into the include; a deploy must not turn it back on.
    config = tmp_path / "config.txt"
    config.write_text(LIVE_20261211, encoding="utf-8")
    speaker.ensure(config)
    off = "# Leveller off (TvShell tray). On: the text of tvshell-leveller.on.txt.\r\n"
    (tmp_path / speaker.INCLUDE).write_bytes(off.encode())
    assert speaker.ensure(config) is False
    assert (tmp_path / speaker.INCLUDE).read_bytes() == off.encode()


def test_ensure_keeps_the_multiband_off_when_the_owner_switched_it_off(tmp_path):
    config = tmp_path / "config.txt"
    config.write_text(LIVE_20261211, encoding="utf-8")
    speaker.ensure(config)
    off = "# multiband off (TvShell tray). On: the text of tvshell-multiband.on.txt.\r\n"
    (tmp_path / speaker.MULTIBAND_INCLUDE).write_bytes(off.encode())
    assert speaker.ensure(config) is False
    assert (tmp_path / speaker.MULTIBAND_INCLUDE).read_bytes() == off.encode()
    assert "reacomp" in (tmp_path / speaker.INCLUDE).read_text(encoding="utf-8"), "leveller on"


def test_ensure_keeps_the_multiband_off_with_a_leveller_switched_off_before_it_split(tmp_path):
    # Until 2026-12-12 the multiband compressor was in the leveller's include, and the owner
    # had switched that off: the first deploy after the split must not turn it back on.
    config = tmp_path / "config.txt"
    config.write_text(LIVE_20261211, encoding="utf-8")
    off = "# Leveller off (TvShell tray). On: the text of tvshell-leveller.on.txt.\r\n"
    (tmp_path / speaker.INCLUDE).write_bytes(off.encode())
    assert speaker.ensure(config) is True
    assert speaker.switched_off((tmp_path / speaker.MULTIBAND_INCLUDE).read_text(encoding="utf-8"))
    assert (tmp_path / speaker.INCLUDE).read_bytes() == off.encode()
    on = (tmp_path / speaker.MULTIBAND_ON).read_text(encoding="utf-8")
    assert on == speaker.MULTIBAND + "\n", "its on text is there for the tray to copy in"


def test_ensure_refreshes_a_leveller_left_on(tmp_path):
    # On with an older chain: the deploy's chain replaces it, in both files.
    config = tmp_path / "config.txt"
    config.write_text(LIVE_20261211, encoding="utf-8")
    (tmp_path / speaker.LEVELLER_ON).write_text("Preamp: 18 dB\n", encoding="utf-8")
    (tmp_path / speaker.INCLUDE).write_text("Preamp: 18 dB\n", encoding="utf-8")
    assert speaker.ensure(config) is True
    for name in (speaker.LEVELLER_ON, speaker.INCLUDE):
        assert (tmp_path / name).read_text(encoding="utf-8") == speaker.LEVELLER + "\n"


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
    # check is not red while the owner has the leveller off on purpose.
    config = tmp_path / "config.txt"
    assert speaker.main(["switch", "--config", str(config)]) == 1
    assert "on =" not in capsys.readouterr().out, "no Equalizer APO is no reading"
    config.write_text(LIVE_20261211, encoding="utf-8")
    assert speaker.main(["switch", "--config", str(config)]) == 0
    assert capsys.readouterr().out == "on = 1\n", "no include yet reads as on"
    speaker.ensure(config)
    assert speaker.main(["switch", "--config", str(config)]) == 0
    assert capsys.readouterr().out == "on = 1\n"
    (tmp_path / speaker.INCLUDE).write_text("# Leveller off (TvShell tray).\n", encoding="utf-8")
    assert speaker.main(["switch", "--config", str(config)]) == 0
    assert capsys.readouterr().out == "on = 0\n"


def test_switch_reads_off_when_only_the_multiband_is_off(tmp_path, capsys):
    # The check measures the whole chain, so either compressor off is the owner's choice.
    config = tmp_path / "config.txt"
    config.write_text(LIVE_20261211, encoding="utf-8")
    speaker.ensure(config)
    (tmp_path / speaker.MULTIBAND_INCLUDE).write_text("# multiband off\n", encoding="utf-8")
    assert speaker.switch(config) == 0
    assert capsys.readouterr().out == "on = 0\n"


def test_switch_reads_the_include_beside_the_config_it_is_given(tmp_path, capsys):
    config = tmp_path / "config.txt"
    config.write_text("", encoding="utf-8")
    (tmp_path / speaker.INCLUDE).write_text(speaker.LEVELLER + "\n", encoding="utf-8")
    assert speaker.switch(config) == 0
    assert capsys.readouterr().out == "on = 1\n"
