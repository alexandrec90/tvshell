"""Read and write SlyGuy add-on settings (Pluto TV, Samsung TV Plus, Plex Live share them).

SlyGuy keeps its settings in a SQLite table ``settings(addon_id, key, value)`` with a
JSON value, in the shared module's profile. Settings owned by the shared module apply
to every SlyGuy add-on. **Close Kodi first**: the add-ons keep settings in memory and
write them back.

    python -m tvshell.slyguy set max_bandwidth 0.7     # Mbit/s cap on stream quality; below a
                                                       # channel's lowest stream, that one plays
    python -m tvshell.slyguy delete max_height
    python -m tvshell.slyguy list
    python -m tvshell.slyguy ensure                # store what REQUIRED says; every deploy does
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

COMMON = "script.module.slyguy"

# What this TV needs stored, whatever a reset or an add-on update did. Every deploy keeps it
# (``ensure``), so it holds without anyone remembering a command.
#
# ``use_ia_hls_live``: SlyGuy hands live HLS (Pluto TV, Samsung TV Plus, Plex Live) to
# inputstream.adaptive while this is on. **Keep it on: Kodi's own HLS demuxer cannot play
# Pluto TV.** Pluto sends audio as a rendition separate from the video, and its ad breaks
# jump the two clocks apart; with it off (2026-12-08, 08:42-11:26) the first Pluto channel
# drifted 243 s out of sync and stalled, and every Pluto channel after that, on a freshly
# started Kodi too, sat "caching" at 0 % on a frozen frame while its segments arrived on
# time. On again, the same channel played at once. The cost is known: inputstream.adaptive
# 21.5.25, the last for Kodi 21, crashed Kodi on Pluto three times on 2026-12-07 (memcpy,
# VCRUNTIME140+0x1bbc7, on its segment worker). The Live TV launcher restarts a crashed
# Kodi on the same channel, so a crash costs seconds where the demuxer cost the channel.
REQUIRED: dict[str, object] = {"use_ia_hls_live": True}


def default_db() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Kodi/userdata/addon_data" / COMMON / "settings.db"


def set_value(db: Path, key: str, value: object, addon_id: str = COMMON) -> None:
    """Store ``value`` (any JSON-encodable value) under ``key``."""
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "REPLACE INTO settings (addon_id, key, value) VALUES (?, ?, ?)",
            (addon_id, key, json.dumps(value)),
        )


def delete_value(db: Path, key: str, addon_id: str = COMMON) -> bool:
    """Remove ``key``; returns whether it existed."""
    with closing(sqlite3.connect(db)) as conn, conn:
        return (
            conn.execute(
                "DELETE FROM settings WHERE addon_id = ? AND key = ?", (addon_id, key)
            ).rowcount
            > 0
        )


def list_values(db: Path, addon_id: str = COMMON) -> dict[str, object]:
    """Every setting stored for ``addon_id``, decoded."""
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute(
            "SELECT key, value FROM settings WHERE addon_id = ? ORDER BY key", (addon_id,)
        )
        return {key: json.loads(value) for key, value in rows}


def ensure(db: Path, required: dict[str, object] | None = None) -> dict[str, object]:
    """Store each of ``required`` (default ``REQUIRED``) that differs; return what changed.

    Nothing without a database (no Kodi, or SlyGuy never run). Safe while Kodi runs:
    SlyGuy writes a setting only when it changes it, and each playback reads them afresh.
    """
    if not db.exists():
        return {}
    wanted = REQUIRED if required is None else required
    current = list_values(db)
    changed = {key: value for key, value in wanted.items() if current.get(key) != value}
    for key, value in changed.items():
        set_value(db, key, value)
    return changed


def parse_value(text: str) -> object:
    """A command-line value as JSON when it is valid JSON (``0.7``, ``true``), else as text."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--db", type=Path, default=None, help="settings.db (default: Kodi's, under %%APPDATA%%)"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_set = sub.add_parser("set")
    p_set.add_argument("key")
    p_set.add_argument("value")
    sub.add_parser("delete").add_argument("key")
    sub.add_parser("list")
    sub.add_parser("ensure")
    args = parser.parse_args(argv)

    db = args.db or default_db()
    if not db.exists():
        print(f"no SlyGuy settings database at {db}", file=sys.stderr)
        return 1
    if args.command == "set":
        set_value(db, args.key, parse_value(args.value))
    elif args.command == "delete" and not delete_value(db, args.key):
        print(f"{args.key} was not set")
    elif args.command == "ensure":
        print(f"stored: {ensure(db)}")
    print(json.dumps(list_values(db), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
