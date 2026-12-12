"""`checks/levels.py`: the measurement behind the `speaker-levels` acceptance check.

A tone straight through, with no filter at all, must read as the 37 dB gap it was made
with: that is the number a leveller has to bring under the check's 16.
"""

import importlib.util
import math
import sys
import tomllib
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "levels.py"
spec = importlib.util.spec_from_file_location("levels_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
levels = importlib.util.module_from_spec(spec)
sys.modules["levels_check"] = levels
spec.loader.exec_module(levels)


def readings(text: str) -> dict[str, float]:
    found = {}
    for line in text.splitlines():
        name, sep, value = line.partition(" = ")
        if sep:
            found[name] = float(value.split()[0])
    return found


def test_an_unfiltered_tone_reads_as_the_gap_it_was_made_with(tmp_path, capsys):
    tone = tmp_path / "in.wav"
    levels.make(tone)
    assert levels.report(tone) == 0
    got = readings(capsys.readouterr().out)
    assert math.isclose(got["step_gap_db"], 37.0, abs_tol=0.2)
    assert math.isclose(got["peak_dbfs"], -3.0, abs_tol=0.2)


def test_a_file_cut_short_is_no_reading(tmp_path, capsys):
    short = tmp_path / "short.wav"
    with wave.open(str(short), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(levels.RATE)
        out.writeframes(b"\x00\x00\x00\x00" * levels.RATE * levels.STEP_SECONDS * 2)
    assert levels.report(short) == 1
    assert "step_gap_db" not in capsys.readouterr().out


def test_the_usage_is_refused_rather_than_guessed():
    assert levels.main([]) == 2
    assert levels.main(["play", "x.wav"]) == 2


def test_the_check_bounds_the_two_readings_report_prints():
    check = tomllib.loads((REPO / "checks" / "speaker-levels.toml").read_text(encoding="utf-8"))
    assert check["measure"] == {"step_gap_db": {"max": 16}, "peak_dbfs": {"below": 0}}
    assert all("levels.py" in step or "Benchmark.exe" in step for step in check["run"])
