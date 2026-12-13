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
2. :data:`MULTIBAND`: ReaXcomp, four bands, 1-8 kHz pressed hard, so bright music comes
   down towards muffled dialogue; +22 dB after it, and LoudMax as the ceiling over that
   gain. On 12 minutes of Pluto audio (2026-12-11) music went from 7.4 LU louder than
   dialogue to 1.5 LU, and the owner heard it and kept it.

Step 2 is switched by the owner from TvShell's tray (``SoundLeveller`` in the helper): the
section includes :data:`INCLUDE`, which holds :data:`MULTIBAND` when on and a comment when
off. A deploy writes the text to :data:`MULTIBAND_ON`, which the tray copies in, and
refreshes :data:`INCLUDE` only while it is on, so a deploy never turns back on what the
owner turned off.

A broadband ReaComp leveller (+28 dB) followed it from 2026-12-11 to 12-12, added because
ReaXcomp alone left steady test tones far apart. On the real Pluto audio it changed the gap
by under a decibel, either way, and alone it had left the gap at 5.4-6 LU, which the owner
could not hear. The owner had it removed; :data:`RETIRED` names its files, which
:func:`ensure` deletes.

    python -m tvshell.speaker ensure     # write the chain; every deploy does
    python -m tvshell.speaker show       # print the section as it is now
    python -m tvshell.speaker switch     # on = 1 / on = 0: the tray switch, for the check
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
# Brings the level back up after ReaXcomp, as the setting the owner approved had it.
MAKEUP_DB = 22

# Step 2: what the tray switch turns on and off.
MULTIBAND = "\n".join(
    [
        f'VSTPlugin: Library "{REAPLUGS}\\reaxcomp-standalone.dll" ChunkData "{REAXCOMP_CHUNK}"',
        f"Preamp: {MAKEUP_DB} dB",
        f'VSTPlugin: Library "{LOUDMAX}" Thresh 1.0 Output 0.97',
    ]
)
# Beside config.txt; Equalizer APO reads an Include relative to the file that has it. The
# helper reads the same names (SoundLeveller.Include and .OnFile).
INCLUDE = "tvshell-multiband.txt"
MULTIBAND_ON = "tvshell-multiband.on.txt"
# The removed leveller's files, deleted by every deploy.
RETIRED = ("tvshell-leveller.txt", "tvshell-leveller.on.txt")

# The speaker's section: the tone (step 1), always, then the switchable compressor.
CHAIN = "\n".join(
    [
        "# Written by tvshell.speaker on every deploy: edit it there, not here.",
        "Preamp: -4 dB",
        "Filter: ON LSC Fc 150 Hz Gain -6 dB",
        "Filter: ON PK Fc 2500 Hz Gain 3 dB Q 1.0",
        f"# The compressor: {MULTIBAND_ON} when TvShell's tray switch is on, a comment when off.",
        f"Include: {INCLUDE}",
    ]
)


def switched_off(include: str | None) -> bool:
    """Whether the include file says the owner turned the compressor off: it exists and
    holds nothing but comments and blank lines. Missing, or holding any chain, reads as on,
    so a deploy puts the current :data:`MULTIBAND` there."""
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
    """Write :data:`CHAIN` as the speaker's section of ``config`` (:data:`CONFIG`), and
    :data:`MULTIBAND` beside it as :data:`MULTIBAND_ON` and, unless the owner switched it off
    from the tray, as :data:`INCLUDE`; delete :data:`RETIRED`. True when anything changed,
    False when it all held, None when Equalizer APO is not installed here."""
    config = config or CONFIG
    if not config.exists():
        return None
    folder = config.parent
    changed = _write_if_changed(folder / MULTIBAND_ON, MULTIBAND + "\n")
    if not switched_off(_read(folder / INCLUDE)):
        changed = _write_if_changed(folder / INCLUDE, MULTIBAND + "\n") or changed
    for name in RETIRED:
        if (folder / name).exists():
            (folder / name).unlink()
            changed = True
    text = config.read_text(encoding="utf-8-sig")
    new = with_chain(text)
    if section(text) != section(new):
        config.write_text(new, encoding="utf-8", newline="\r\n")
        changed = True
    return changed


def switch(config: Path) -> int:
    """Print the tray switch as ``on = 1`` or ``on = 0``: the ``owner_switch`` of
    ``checks/speaker-levels.toml``, so the check is not red while the owner has the
    compressor off on purpose. Exits 1, printing no ``on``, where Equalizer APO is not
    installed, which devkit's ``acceptance.py`` reads as on, so the check still runs."""
    if not config.exists():
        print(f"{config}: not found")
        return 1
    off = switched_off(_read(config.parent / INCLUDE))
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
