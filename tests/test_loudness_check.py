"""`checks/loudness.py`: the measurement behind the `speaker-levels` acceptance check.

It must agree with BS.1770 where the standard says what the answer is, and read the gap
between two marked stretches as the difference in their loudness.
"""

import importlib.util
import math
import struct
import sys
import tomllib
import wave
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "loudness.py"
spec = importlib.util.spec_from_file_location("loudness_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
loudness = importlib.util.module_from_spec(spec)
sys.modules["loudness_check"] = loudness
spec.loader.exec_module(loudness)

RATE = 48000


def tone_file(path: Path, levels_dbfs: list[tuple[float, int]], rate: int = RATE) -> Path:
    """A stereo 16-bit 997 Hz sine, `(dBFS of its peak, seconds)` after one another."""
    frames = bytearray()
    n = 0
    for db, seconds in levels_dbfs:
        amp = 10 ** (db / 20) * 32767
        for _ in range(rate * seconds):
            value = int(amp * math.sin(2 * math.pi * 997 * n / rate))
            frames += struct.pack("<hh", value, value)
            n += 1
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(bytes(frames))
    return path


def readings(text: str) -> dict[str, float]:
    found = {}
    for line in text.splitlines():
        name, sep, value = line.partition(" = ")
        if sep:
            found[name] = float(value.split()[0])
    return found


def test_the_k_weighting_at_48_khz_is_the_one_bs_1770_publishes():
    (shelf_b, shelf_a), (high_b, high_a) = loudness.coefficients(48000)
    published_shelf = (1.53512485958697, -2.69169618940638, 1.19839281085285)
    assert shelf_b == pytest.approx(published_shelf, abs=1e-4)
    assert shelf_a == pytest.approx((-1.69065929318241, 0.73248077421585), abs=1e-4)
    assert high_b == (1.0, -2.0, 1.0)
    assert high_a == pytest.approx((-1.99004745483398, 0.99007225036621), abs=1e-4)


def test_a_tone_at_minus_20_dbfs_in_both_channels_reads_minus_20_lufs(tmp_path):
    """BS.1770's calibration: a 997 Hz sine at full scale in one channel is -3.01 LKFS,
    so in both it is 0."""
    recording = loudness.Recording(tone_file(tmp_path / "t.wav", [(-20.0, 6)]))
    for window in recording.windows(1, 3):
        assert window == pytest.approx(-20.0, abs=0.1)


def test_music_15_db_over_dialogue_reads_as_a_15_lu_gap(tmp_path, capsys):
    path = tone_file(tmp_path / "t.wav", [(-25.0, 10), (-10.0, 10)])
    assert loudness.report(path, music=[(11, 17)], dialogue=[(1, 7)]) == 0
    got = readings(capsys.readouterr().out)
    assert got["music_minus_dialogue_lu"] == pytest.approx(15.0, abs=0.2)
    assert got["peak_dbfs"] == pytest.approx(-10.0, abs=0.1)


def test_stretches_past_the_end_of_the_recording_are_no_reading(tmp_path, capsys):
    path = tone_file(tmp_path / "t.wav", [(-20.0, 5)])
    assert loudness.report(path, music=[(1, 4)], dialogue=[(0, 2)]) == 1
    assert "music_minus_dialogue_lu" not in capsys.readouterr().out


def test_a_stretch_is_whole_seconds_start_before_end():
    assert loudness.stretches("110-157, 505-607") == [(110, 157), (505, 607)]
    for wrong in ("110", "157-110", "1.5-3", "a-b"):
        with pytest.raises(Exception, match="not a <start>-<end>"):
            loudness.stretches(wrong)


def test_the_check_measures_real_kodi_audio_in_lu_not_test_tones():
    check = tomllib.loads((REPO / "checks" / "speaker-levels.toml").read_text(encoding="utf-8"))
    assert check["measure"] == {
        "music_minus_dialogue_lu": {"max": 2, "min": -2},
        "peak_dbfs": {"below": 0},
    }
    run = " ".join(check["run"])
    assert "kodi-pluto-20261211.wav" in run and "Benchmark.exe" in run
    assert "--music" in run and "--dialogue" in run
    assert not (REPO / "checks" / "levels.py").exists(), "the tone test is a stand-in"
