"""Measure what Equalizer APO does to quiet and loud audio, for `speaker-levels.toml`.

`make` writes a 1 kHz tone that steps from -60 to -3 dBFS, four seconds a step.
Equalizer APO's `Benchmark.exe` runs it through the speaker's filter chain into a file,
and `report` reads each step's level from its last second, once attack and release have
settled. It prints each step, then the two readings the check bounds, as devkit's
`acceptance.py` reads them:

    step_gap_db = <the -3 dBFS step out, less the -40 dBFS step out>
    peak_dbfs = <the loudest sample out>

Put in, the two steps are 37 dB apart. A leveller brings them closer; a limiter that
only lifts quiet audio leaves them as they were. Stdlib only: devkit runs it with the
machine's Python, outside any virtualenv.
"""

from __future__ import annotations

import array
import math
import struct
import sys
import wave
from pathlib import Path

RATE = 48000
STEP_SECONDS = 4
STEPS_DBFS = (-60, -50, -40, -30, -20, -10, -3)
# The steps that stand for speech and for music.
QUIET, LOUD = STEPS_DBFS.index(-40), STEPS_DBFS.index(-3)
FLOOR = 1e-12


def make(path: Path) -> None:
    """The stepped tone, 16-bit stereo, as `path`."""
    frames = bytearray()
    for db in STEPS_DBFS:
        amp = 10 ** (db / 20)
        for n in range(RATE * STEP_SECONDS):
            value = int(amp * 32767 * math.sin(2 * math.pi * 1000 * n / RATE))
            frames += struct.pack("<hh", value, value)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(bytes(frames))


def left_channel(path: Path) -> tuple[list[float], int]:
    """The left channel as floats in [-1, 1], and its rate. Benchmark writes 32-bit float."""
    with wave.open(str(path), "rb") as source:
        channels, width = source.getnchannels(), source.getsampwidth()
        rate, raw = source.getframerate(), source.readframes(source.getnframes())
    if width == 4:
        data: list[float] = list(array.array("f", raw))
    elif width == 2:
        data = [x / 32768 for x in array.array("h", raw)]
    else:
        raise SystemExit(f"{path}: {width * 8}-bit samples are not read here")
    return data[::channels], rate


def dbfs(value: float) -> float:
    return 20 * math.log10(max(value, FLOOR))


def step_levels(samples: list[float], rate: int) -> list[float]:
    """Each step's level, in dBFS of a sine's peak, from its last second."""
    levels = []
    for step in range(len(samples) // (rate * STEP_SECONDS)):
        start = (step * STEP_SECONDS + STEP_SECONDS - 1) * rate
        chunk = samples[start : start + rate]
        rms = math.sqrt(sum(x * x for x in chunk) / len(chunk))
        levels.append(dbfs(rms * math.sqrt(2)))
    return levels


def report(path: Path) -> int:
    samples, rate = left_channel(path)
    levels = step_levels(samples, rate)
    for step, level in enumerate(levels):
        print(
            f"step {step} in {STEPS_DBFS[step] if step < len(STEPS_DBFS) else '?'}: {level:6.1f} dBFS"
        )
    if len(levels) <= LOUD:
        print(f"{path}: {len(levels)} steps, not the {len(STEPS_DBFS)} made", file=sys.stderr)
        return 1
    print(f"step_gap_db = {levels[LOUD] - levels[QUIET]:.1f} dB")
    print(f"peak_dbfs = {dbfs(max(abs(x) for x in samples)):.1f} dBFS")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("make", "report"):
        print("usage: levels.py make|report <file.wav>", file=sys.stderr)
        return 2
    if argv[0] == "make":
        make(Path(argv[1]))
        return 0
    return report(Path(argv[1]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
