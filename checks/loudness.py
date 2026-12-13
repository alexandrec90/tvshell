"""How much louder music comes out than dialogue, for the `speaker-levels` check.

The owner's complaint is music much louder than dialogue on what they watch. So this
measures it on a real recording of Kodi's output, after the speaker's Equalizer APO
chain, in the terms of the complaint: loudness units between the music stretches and the
dialogue stretches a person marked in the recording.

    python loudness.py report out.wav --music 110-157,505-607 --dialogue 0-100,330-415

Each stretch is seconds from the start. A window is short-term loudness (ITU-R BS.1770:
K-weighted, three seconds), one starting each second of the stretch. It prints each
side's mean, then the two readings the check bounds, as devkit's `acceptance.py` reads
them:

    music_minus_dialogue_lu = <music's mean less dialogue's>
    peak_dbfs = <the loudest sample in the whole file>

The K-weighting coefficients are derived for the file's rate as libebur128 derives them,
which gives BS.1770's published values at 48 kHz (`coefficients`). Stdlib only, because
devkit runs it with the machine's Python outside any virtualenv. It filters only the
marked stretches, with a second's run-in each, so twelve minutes of audio take about a
minute.
"""

from __future__ import annotations

import argparse
import array
import math
import sys
import wave
from collections.abc import Sequence
from pathlib import Path

WINDOW_SECONDS = 3
# Seconds filtered before a stretch, so the filters have settled where its windows start.
RUN_IN = 1
SILENT = -120.0
# BS.1770's pre-filter (a high shelf) and its RLB high-pass, as libebur128 states them.
SHELF_HZ, SHELF_DB, SHELF_Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
HIGHPASS_HZ, HIGHPASS_Q = 38.13547087602444, 0.5003270373238773

Biquad = tuple[tuple[float, float, float], tuple[float, float]]


def coefficients(rate: int) -> tuple[Biquad, Biquad]:
    """`((b, a), (b, a))` of the two K-weighting stages at `rate`; each `a` without its 1."""
    k = math.tan(math.pi * SHELF_HZ / rate)
    vh = 10 ** (SHELF_DB / 20)
    vb = vh**0.4996667741545416
    a0 = 1 + k / SHELF_Q + k * k
    shelf = (
        (
            (vh + vb * k / SHELF_Q + k * k) / a0,
            2 * (k * k - vh) / a0,
            (vh - vb * k / SHELF_Q + k * k) / a0,
        ),
        (2 * (k * k - 1) / a0, (1 - k / SHELF_Q + k * k) / a0),
    )
    k = math.tan(math.pi * HIGHPASS_HZ / rate)
    a0 = 1 + k / HIGHPASS_Q + k * k
    highpass = ((1.0, -2.0, 1.0), (2 * (k * k - 1) / a0, (1 - k / HIGHPASS_Q + k * k) / a0))
    return shelf, highpass


def energy_per_second(samples: Sequence[float], rate: int) -> list[float]:
    """The sum of the K-weighted samples' squares in each whole second of `samples`."""
    ((b0, b1, b2), (a1, a2)), ((c0, c1, c2), (d1, d2)) = coefficients(rate)
    x1 = x2 = y1 = y2 = z1 = z2 = 0.0
    sums, total, count = [], 0.0, 0
    for x in samples:
        y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        z = c0 * y + c1 * y1 + c2 * y2 - d1 * z1 - d2 * z2
        x2, x1, y2, y1, z2, z1 = x1, x, y1, y, z1, z
        total += z * z
        count += 1
        if count == rate:
            sums.append(total)
            total, count = 0.0, 0
    return sums


def stretches(text: str) -> list[tuple[int, int]]:
    """`"110-157,505-607"` as `[(110, 157), (505, 607)]`, seconds, end excluded."""
    found = []
    for part in text.split(","):
        start, sep, end = part.strip().partition("-")
        if not sep or not start.isdigit() or not end.isdigit() or int(end) <= int(start):
            raise argparse.ArgumentTypeError(f"{part!r} is not a <start>-<end> in whole seconds")
        found.append((int(start), int(end)))
    return found


class Recording:
    """A PCM WAV file, read a stretch at a time."""

    def __init__(self, path: Path):
        self.path = path
        with wave.open(str(path), "rb") as source:
            self.channels, self.width = source.getnchannels(), source.getsampwidth()
            self.rate, self.frames = source.getframerate(), source.getnframes()
        if self.width not in (2, 4):
            raise SystemExit(f"{path}: {self.width * 8}-bit samples are not read here")
        self.full_scale = float(1 << (8 * self.width - 1))

    @property
    def seconds(self) -> float:
        return self.frames / self.rate

    def read(self, start: int, count: int) -> array.array:
        """`count` frames from frame `start`, interleaved, as integers."""
        with wave.open(str(self.path), "rb") as source:
            source.setpos(start)
            raw = source.readframes(count)
        data = array.array("h" if self.width == 2 else "i")
        data.frombytes(raw)
        if sys.byteorder == "big":
            data.byteswap()
        return data

    def windows(self, first: int, end: int) -> list[float]:
        """Short-term loudness of each window starting at second `first` up to `end`."""
        begin = max(0, first - RUN_IN)
        need = end - 1 + WINDOW_SECONDS
        data = self.read(begin * self.rate, (need - begin) * self.rate)
        seconds = [0.0] * (need - begin)
        for channel in range(self.channels):
            for i, value in enumerate(energy_per_second(data[channel :: self.channels], self.rate)):
                seconds[i] += value
        scale = 1 / (self.full_scale**2 * WINDOW_SECONDS * self.rate)
        found = []
        for second in range(first, end):
            i = second - begin
            mean_square = sum(seconds[i : i + WINDOW_SECONDS]) * scale
            found.append(-0.691 + 10 * math.log10(mean_square) if mean_square > 0 else SILENT)
        return found

    def peak_dbfs(self) -> float:
        loudest, chunk = 0, self.rate * 60
        for start in range(0, self.frames, chunk):
            data = self.read(start, chunk)
            if data:
                loudest = max(loudest, max(data), -min(data))
        return 20 * math.log10(loudest / self.full_scale) if loudest else SILENT


def mean_loudness(recording: Recording, marked: list[tuple[int, int]]) -> tuple[float, int]:
    """The mean of every window in `marked`, and how many there were."""
    found = [value for start, end in marked for value in recording.windows(start, end)]
    return sum(found) / len(found), len(found)


def report(path: Path, music: list[tuple[int, int]], dialogue: list[tuple[int, int]]) -> int:
    recording = Recording(path)
    last = max(end for _, end in music + dialogue) - 1 + WINDOW_SECONDS
    if last > recording.seconds:
        print(
            f"{path}: {recording.seconds:.0f} s long, and the stretches reach {last} s",
            file=sys.stderr,
        )
        return 1
    music_lufs, music_n = mean_loudness(recording, music)
    dialogue_lufs, dialogue_n = mean_loudness(recording, dialogue)
    print(f"music:    {music_lufs:6.1f} LUFS, mean of {music_n} short-term windows")
    print(f"dialogue: {dialogue_lufs:6.1f} LUFS, mean of {dialogue_n} short-term windows")
    print(f"music_minus_dialogue_lu = {music_lufs - dialogue_lufs:.1f} LU")
    print(f"peak_dbfs = {recording.peak_dbfs():.1f} dBFS")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    verb = sub.add_parser("report", help="measure music against dialogue in a recording")
    verb.add_argument("wav", type=Path)
    verb.add_argument("--music", type=stretches, required=True)
    verb.add_argument("--dialogue", type=stretches, required=True)
    args = parser.parse_args(argv)
    return report(args.wav, args.music, args.dialogue)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
