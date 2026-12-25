"""`checks/tubi_prime.py`: the measurement behind the `tubi-prime` acceptance check."""

from __future__ import annotations

import importlib.util
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from tvshell import steam_shortcuts, tiles

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("tubi_prime", REPO / "checks" / "tubi_prime.py")
assert spec and spec.loader
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

SINCE, NOW = datetime(2026, 12, 25, 12), datetime(2026, 12, 25, 20)


def line(clock: str, text: str, level: str = "INFO ") -> str:
    return f"2026-12-25 {clock}.000 {level} x[12] {text}"


TUBI = "tubi launcher: chrome browser pid 9"
TUBI_CLOSED = "tubi launcher: closed (exit code 0)"
PRIME = "kodi launcher: prime (starting Kodi, pid 9)"


@pytest.mark.parametrize(
    ("log", "seen", "failed"),
    [
        ([], 0, 0),
        ([line("13:00:00", TUBI), line("13:30:00", TUBI_CLOSED)], 1, 0),
        ([line("13:00:00", TUBI), line("13:01:00", TUBI_CLOSED)], 0, 0),
        ([line("11:00:00", TUBI), line("11:30:00", TUBI_CLOSED)], 0, 0),  # before the install
        # Prime opened in a Kodi already running, then another section: still two minutes of it
        (
            [
                line("13:00:00", "kodi launcher: prime (Kodi already running, pid 9)"),
                line("13:05:00", "kodi launcher: gem (Kodi already running, pid 9)"),
            ],
            1,
            0,
        ),
        ([line("13:00:00", PRIME), line("13:01:00", TUBI), line("13:01:30", TUBI_CLOSED)], 0, 0),
        # still open now
        ([line("13:00:00", TUBI), line("14:00:00", TUBI_CLOSED), line("19:00:00", PRIME)], 2, 0),
        ([line("13:00:00", "kodi launcher: gem (starting Kodi, pid 9)")], 0, 0),
        ([line("13:00:00", "tubi launcher: cannot start chrome.exe: x", "ERROR")], 0, 1),
        ([line("13:00:00", PRIME), line("13:01:00", "kodi launcher: no answer", "ERROR")], 1, 1),
        (["not a log line"], 0, 0),
    ],
)
def test_watched(log, seen, failed) -> None:
    assert check.watched(log, SINCE, NOW) == {"services_watched": seen, "failed_opens": failed}


def test_tiles_are_read_from_what_steam_shortcuts_writes(tmp_path) -> None:
    data, _ = steam_shortcuts.apply(
        steam_shortcuts.dump({"shortcuts": {}}), tiles.tiles(tmp_path), ()
    )
    assert check.tiles_in_steam([data]) == 2
    assert check.tiles_in_steam([]) == 0


@pytest.mark.parametrize(("rows", "expected"), [([(1,)], 1), ([(0,)], 0), ([], 0)])
def test_addon_enabled_reads_the_newest_database(tmp_path, rows, expected) -> None:
    folder = tmp_path / "userdata" / "Database"
    folder.mkdir(parents=True)
    assert check.addon_enabled(tmp_path) == 0
    (folder / "Addons9.db").write_bytes(b"old")
    db = sqlite3.connect(folder / "Addons33.db")
    db.execute("CREATE TABLE installed (addonID TEXT, enabled INTEGER)")
    db.executemany(f"INSERT INTO installed VALUES ('{check.ADDON}', ?)", rows)  # noqa: S608 - a constant
    db.commit()
    db.close()
    assert check.addon_enabled(tmp_path) == expected


def test_main_prints_every_reading(tmp_path, capsys) -> None:
    assert check.main([str(tmp_path), "--kodi", str(tmp_path), "--steam", str(tmp_path)]) == 0
    assert capsys.readouterr().out == (
        "tiles_in_steam = 0\nprime_addon_enabled = 0\nservices_watched = 0\nfailed_opens = 0\n"
    )
