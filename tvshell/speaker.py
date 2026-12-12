"""The Bose Revolve II's Equalizer APO chain: quiet speech and loud music close in level.

The owner asked for it several times: speech came out far quieter than music on the
speaker. What runs is the speaker's section of Equalizer APO's ``config.txt`` (the lines
under ``Device: <its GUID>``), and nothing kept it: sessions edited it by hand, and the
one that added LoudMax, a limiter, widened the gap. So the section is :data:`CHAIN`, and
every deploy writes it (:func:`ensure`), the ``--if-stale`` one included. The rest of the
file, the ``TestBench`` section ``checks/speaker-levels.toml`` measures through included,
is left as it is.

The chain, in order:

1. The speaker's tone: less bass, a little more presence.
2. ReaXcomp, four bands: 1-8 kHz pressed hard, so bright music comes down towards muffled
   dialogue (7.4 LU -> 1.5 LU on 12 minutes of Pluto audio, 2026-12-11).
3. **ReaComp, broadband: the leveller.** ReaXcomp alone left a 1 kHz tone at -40 and
   -3 dBFS 27.6 dB apart (37 dB in): no band of it presses everything that is loud. Here
   everything over -45 dB RMS is pressed 4:1, with a 250 ms release so speech between
   loud passages is not pumped.
4. +28 dB, so quiet speech comes up where the compressor brought the loud parts down.
5. LoudMax as the ceiling: the compressor's attack lets a transient through, and the gain
   would clip it.

Step 2 is :data:`MULTIBAND` and steps 3-5 :data:`LEVELLER`, and the owner switches each from
a tray icon of TvShell's of its own (``SoundLeveller.Multiband`` and ``.Leveller`` in the
helper; asked for on 2026-12-12). The section includes each one's file (:data:`SWITCHES`),
which holds its text when on and a comment when off. A deploy writes the text to the
``.on.txt`` beside it, which the icon copies in, and refreshes the include only while it is
on, so a deploy never turns back on what the owner turned off.

Measured through ``Benchmark.exe`` on 2026-12-11: the -40 and -3 dBFS steps 10.8 dB apart
(``step_gap_db``, the check wants <= 16) with the peak at -2.3 dBFS.

    python -m tvshell.speaker ensure     # write the chain; every deploy does
    python -m tvshell.speaker show       # print the section as it is now
    python -m tvshell.speaker switch     # on = 1 / on = 0: the tray switches, for the check
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

CONFIG = Path(r"C:\Program Files\EqualizerAPO\config\config.txt")
# The Bose Revolve II SoundLink's endpoint, as Equalizer APO names it.
GUID = "{077ff41c-d517-4090-8739-d579de5f4189}"
REAPLUGS = r"C:\Program Files\VSTPlugins\ReaPlugs"
LOUDMAX = r"C:\Program Files\EqualizerAPO\config\VSTPlugins\LoudMax64.dll"

# ReaXcomp ignores named parameters, so its state is its chunk: 4 bands at 322 Hz / 1 kHz /
# 8 kHz, the lowest left alone, 1-8 kHz at 26:1 from -50 dB (+2 dB), 75 ms attack, 1.3 s
# release, 250 ms RMS.
REAXCOMP_CHUNK = (
    "OAAAAAQAAACedcmaHiF0QAAAAAAAAPA/AAAAQOF6hD8AAAAAAADwPwAAAAAAAAAASwAAAAAFAAD6AAAAEAAAAA4x"
    "tZ2TPY9AAAAAAAAA8D8AAABA4XqEP/OjmiWx//8/AAAAAAAAAABLAAAAAAUAAPoAAAAQAAAA3MXsnsnEv0AAAADA"
    "9Sj0PwAAAODiNmo/AAAAAADAOUAAAAAAAAAAAEsAAAAABQAA+gAAABAAAAAAAAAAAHDXQAAAAAAAAPA/AAAA4OI2"
    "aj+2R+Gc69EjQAAAAAAAAAAASwAAAAAFAAD6AAAAEAAAAAEAAAABAAAAAAAAAAAA8D8AAAAA"
)

# The leveller (step 3 above).
THRESHOLD_DB = -45.0
RATIO = 4.0
RELEASE = 0.05  # of ReaComp's 0-5 s range: 250 ms
MAKEUP_DB = 28


def reacomp_threshold(db: float) -> float:
    """ReaComp's ``Thresh`` as Equalizer APO passes it: the amplitude, 0.01 for -40 dB RMS.
    Read off ``Benchmark.exe`` on 2026-12-11."""
    return round(10 ** (db / 20), 4)


def reacomp_ratio(ratio: float) -> float:
    """ReaComp's ``Ratio``: 0.01 is 2:1, 0.02 is 3:1, 1.0 is limiting. Read off
    ``Benchmark.exe`` on 2026-12-11, one per hundredth up to 5:1."""
    if ratio < 1:
        raise ValueError(f"a ratio below 1:1 expands: {ratio}")
    return round((ratio - 1) / 100, 4)


def static_gap(gap_in: float, quiet_in: float, threshold: float, ratio: float) -> float:
    """What a compressor's static curve leaves of ``gap_in`` dB between a quiet level and a
    louder one, the quiet one at ``quiet_in``: the part above ``threshold`` is divided by
    ``ratio``."""
    loud_in = quiet_in + gap_in

    def out(level: float) -> float:
        return level if level <= threshold else threshold + (level - threshold) / ratio

    return out(loud_in) - out(quiet_in)


# Step 2 and steps 3-5, each turned on and off by a tray switch of its own (``SoundLeveller``
# in the helper): the speaker's section includes each one's file, which holds its text when on
# and a comment when off.
MULTIBAND = (
    f'VSTPlugin: Library "{REAPLUGS}\\reaxcomp-standalone.dll" ChunkData "{REAXCOMP_CHUNK}"'
)
LEVELLER = "\n".join(
    [
        f'VSTPlugin: Library "{REAPLUGS}\\reacomp-standalone.dll"'
        f" Thresh {reacomp_threshold(THRESHOLD_DB)} Ratio {reacomp_ratio(RATIO)}"
        f" Release {RELEASE}",
        f"Preamp: {MAKEUP_DB} dB",
        f'VSTPlugin: Library "{LOUDMAX}" Thresh 1.0 Output 0.97',
    ]
)
# Beside config.txt; Equalizer APO reads an Include relative to the file that has it. The
# helper names them the same way: tvshell-<name>.txt, and tvshell-<name>.on.txt.
MULTIBAND_INCLUDE = "tvshell-multiband.txt"
MULTIBAND_ON = "tvshell-multiband.on.txt"
INCLUDE = "tvshell-leveller.txt"
LEVELLER_ON = "tvshell-leveller.on.txt"
# (include, on file, text), in the chain's order.
SWITCHES = (
    (MULTIBAND_INCLUDE, MULTIBAND_ON, MULTIBAND),
    (INCLUDE, LEVELLER_ON, LEVELLER),
)

# The speaker's section: the tone (step 1), always, then the two switchable compressors.
CHAIN = "\n".join(
    [
        "# Written by tvshell.speaker on every deploy: edit it there, not here.",
        "Preamp: -4 dB",
        "Filter: ON LSC Fc 150 Hz Gain -6 dB",
        "Filter: ON PK Fc 2500 Hz Gain 3 dB Q 1.0",
        "# Each include: its .on.txt when TvShell's tray switch for it is on, a comment when off.",
        f"Include: {MULTIBAND_INCLUDE}",
        f"Include: {INCLUDE}",
    ]
)


def switched_off(include: str | None) -> bool:
    """Whether the include file says the owner turned the leveller off: it exists and holds
    nothing but comments and blank lines. Missing, or holding any chain, reads as on, so a
    deploy puts the current :data:`LEVELLER` there."""
    if include is None:
        return False
    return all(not line.strip() or line.lstrip().startswith("#") for line in include.splitlines())


def _is_device(line: str) -> bool:
    return line.strip().lower().startswith("device:")


def _bounds(lines: list[str], guid: str) -> tuple[int, int] | None:
    """The index of the ``Device: <guid>`` line and of the first line after its section.
    Blank and comment lines right before the next ``Device:`` are that section's heading."""
    for i, line in enumerate(lines):
        if _is_device(line) and line.split(":", 1)[1].strip().lower() == guid.lower():
            end = next((j for j in range(i + 1, len(lines)) if _is_device(lines[j])), len(lines))
            if end < len(lines):
                while end > i + 1 and (
                    not lines[end - 1].strip() or lines[end - 1].startswith("#")
                ):
                    end -= 1
            return i, end
    return None


def section(text: str, guid: str = GUID) -> str | None:
    """The lines under ``Device: <guid>`` up to the next section, or None."""
    lines = text.splitlines()
    found = _bounds(lines, guid)
    return "\n".join(lines[found[0] + 1 : found[1]]).strip("\n") if found else None


def with_chain(text: str, chain: str = CHAIN, guid: str = GUID) -> str:
    """``text`` with the device's section replaced by ``chain``, appended when it has none.
    Every other line is kept, and a blank line stays between sections."""
    lines = text.splitlines()
    found = _bounds(lines, guid)
    if found:
        tail = lines[found[1] :]
        while tail and not tail[0].strip():
            tail.pop(0)
        body = [*lines[: found[0] + 1], *chain.splitlines(), *([""] if tail else [])]
        return "\n".join([*body, *tail]) + "\n"
    head = text.rstrip("\n")
    return (head + "\n\n" if head else "") + f"Device: {guid}\n{chain}\n"


def _write_if_changed(path: Path, text: str) -> bool:
    """Write ``text`` with Windows line endings unless ``path`` already holds it."""
    if path.exists() and path.read_text(encoding="utf-8-sig").replace("\r\n", "\n") == text:
        return False
    path.write_text(text, encoding="utf-8", newline="\r\n")
    return True


def _read(path: Path) -> str | None:
    return path.read_text(encoding="utf-8-sig") if path.exists() else None


def ensure(config: Path | None = None) -> bool | None:
    """Write :data:`CHAIN` as the speaker's section of ``config`` (:data:`CONFIG`), and each
    of :data:`SWITCHES` beside it: its text as its ``.on.txt`` and, unless the owner switched
    it off from the tray, as its include. True when anything changed, False when it all held,
    None when Equalizer APO is not installed here.

    Before the multiband compressor had a switch of its own it was part of the leveller's
    include, so a leveller the owner had switched off had it off too: a missing multiband
    include then starts off, not on."""
    config = config or CONFIG
    if not config.exists():
        return None
    folder = config.parent
    changed = False
    if not (folder / MULTIBAND_INCLUDE).exists() and switched_off(_read(folder / INCLUDE)):
        (folder / MULTIBAND_INCLUDE).write_text(
            "# multiband off (TvShell tray), with the leveller it was part of.\n",
            encoding="utf-8",
            newline="\r\n",
        )
        changed = True
    for include, on_file, text in SWITCHES:
        changed = _write_if_changed(folder / on_file, text + "\n") or changed
        if not switched_off(_read(folder / include)):
            changed = _write_if_changed(folder / include, text + "\n") or changed
    text = config.read_text(encoding="utf-8-sig")
    new = with_chain(text)
    if section(text) != section(new):
        config.write_text(new, encoding="utf-8", newline="\r\n")
        changed = True
    return changed


def switch(config: Path) -> int:
    """Print the tray switches as ``on = 1`` when both are on, else ``on = 0``: the
    ``owner_switch`` of ``checks/speaker-levels.toml``, which measures the whole chain, so
    the check is not red while the owner has either compressor off on purpose. Exits 1,
    printing no ``on``, where Equalizer APO is not installed, which devkit's
    ``acceptance.py`` reads as on, so the check still runs."""
    if not config.exists():
        print(f"{config}: not found")
        return 1
    off = any(switched_off(_read(config.parent / include)) for include, _, _ in SWITCHES)
    print(f"on = {0 if off else 1}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("action", choices=("ensure", "show", "switch"))
    parser.add_argument("--config", type=Path, default=CONFIG)
    args = parser.parse_args(argv)
    if args.action == "switch":
        return switch(args.config)
    if args.action == "show":
        if not args.config.exists():
            print(f"{args.config}: not found")
            return 1
        print(section(args.config.read_text(encoding="utf-8-sig")) or f"no section for {GUID}")
        return 0
    changed = ensure(args.config)
    if changed is None:
        print(f"{args.config}: not found")
        return 1
    print("speaker chain: written" if changed else "speaker chain: as it was")
    return 0


if __name__ == "__main__":
    sys.exit(main())
