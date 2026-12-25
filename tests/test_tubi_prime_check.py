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

SINCE = datetime(2026, 12, 25, 12)


def line(clock: str, text: str, level: str = "INFO ") -> str:
    return f"2026-12-25 {clock}.000 {level} x[12] {text}"


TUBI = "tubi launcher: chrome browser pid 9"
TUBI_CLOSED = "tubi launcher: closed (exit code 0)"
PRIME = "kodi launcher: prime (starting Kodi, pid 9)"


def minutes(service: str, count: int, playing: int = 1, day: int = 25) -> list[str]:
    return [
        f"2026-12-{day} 13:{m:02}:07 service={service} playing={playing} title=1"
        for m in range(count)
    ]


@pytest.mark.parametrize(
    ("log", "seen", "tubi", "prime", "idle"),
    [
        ([], 0, 0, 0, 0),
        (minutes("tubi", 5), 1, 5, 0, 0),
        (minutes("tubi", 4), 0, 4, 0, 0),  # a trailer, or the adverts
        # Regression (2026-12-25): a blank film or a title stuck loading, left open, was watched
        (minutes("tubi", 30, playing=0) + minutes("prime", 30, playing=0), 0, 0, 0, 60),
        # on different days, which never passed
        (minutes("tubi", 9, day=25) + minutes("prime", 9, day=28), 2, 9, 9, 0),
        (minutes("tubi", 1) * 9, 0, 1, 0, 0),  # one minute, however often it is written
        (["not a log line"], 0, 0, 0, 0),
    ],
)
def test_watched_is_a_title_that_played(log, seen, tubi, prime, idle) -> None:
    assert check.watched(log) == {
        "services_watched": seen,
        "tubi_minutes_played": tubi,
        "prime_minutes_played": prime,
        "minutes_open_not_playing": idle,
    }


@pytest.mark.parametrize(
    ("log", "failed"),
    [
        ([line("13:00:00", TUBI), line("13:30:00", TUBI_CLOSED)], 0),
        ([line("13:00:00", "tubi launcher: cannot start chrome.exe: x", "ERROR")], 1),
        ([line("11:00:00", "tubi launcher: cannot start chrome.exe: x", "ERROR")], 0),  # before
        ([line("13:00:00", PRIME), line("13:01:00", "kodi launcher: no answer", "ERROR")], 1),
        # Live TV's failure is not Prime Video's
        (
            [
                line("13:00:00", PRIME),
                line("13:05:00", "kodi launcher: tv (Kodi already running, pid 9)"),
                line("13:06:00", "kodi launcher: no answer", "ERROR"),
            ],
            0,
        ),
        (["not a log line"], 0),
    ],
)
def test_failed_opens(log, failed) -> None:
    assert check.failed_opens(log, SINCE) == failed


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
        "tiles_in_steam = 0\nprime_addon_enabled = 0\nservices_watched = 0\n"
        "tubi_minutes_played = 0\nprime_minutes_played = 0\nminutes_open_not_playing = 0\n"
        "failed_opens = 0\n"
    )
