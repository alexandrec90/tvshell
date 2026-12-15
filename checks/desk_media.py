"""Whether a desk monitor is in standby while something on the desk plays, for `desk-media`.

The owner asked (2026-12-14) that the monitors never go off while media plays on them, a
YouTube video say. This samples the moment it runs, through the installed helper's
read-only `desk-blank read` mode: the desk monitors' power mode as they answer DDC/CI
(VCP 0xD6: 1 on, 4 standby), the power plan's monitor timeout, the seconds since the last
input, and which app with a window on the desk is playing sound, if any:

    standby_while_desk_media = <1 when a desk monitor is in standby and something plays>
    desk_media_playing = <1 when an app on the desk is playing sound>
    desk_standby = <1 when a desk monitor answers as in standby>
    idle_past_timeout = <1 once the desk is idle past the timeout and its 30 s grace>

    python desk_media.py report <installed TvShell.exe>

Stdlib only, as devkit runs it with the machine's Python.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

READ = re.compile(r"power=(-?\d+) timeout=(\d+) idle=(\d+) media=(\S+)")
STANDBY = 4  # VCP 0xD6: 1 on, 4 standby
GRACE = 30  # seconds past the timeout before the helper reads a still-lit desk as held on


def measure(output: str) -> dict[str, int]:
    """The four readings from `desk-blank read`'s line. Pure; raises ValueError on another."""
    found = READ.search(output)
    if not found:
        raise ValueError(f"not a desk-blank read line: {output!r}")
    power, timeout, idle = (int(found.group(i)) for i in (1, 2, 3))
    playing = found.group(4) != "-"
    standby = power == STANDBY
    return {
        "standby_while_desk_media": int(standby and playing),
        "desk_media_playing": int(playing),
        "desk_standby": int(standby),
        "idle_past_timeout": int(timeout > 0 and idle >= timeout + GRACE),
    }


def report(exe: Path) -> int:
    done = subprocess.run(  # noqa: S603 - the installed helper, fixed arguments
        [str(exe), "desk-blank", "read"], capture_output=True, text=True, check=False, timeout=60
    )
    for name, value in measure(done.stdout).items():
        print(f"{name} = {value}")
    print(f"# {done.stdout.strip()}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report")
    rep.add_argument("exe", type=Path)
    args = parser.parse_args(argv)
    return report(args.exe)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
