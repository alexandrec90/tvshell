"""`checks/steam_game_tv.py`: the measurement behind the `steam-game-tv` acceptance check."""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "checks" / "steam_game_tv.py"
spec = importlib.util.spec_from_file_location("steam_game_tv_check", SCRIPT)
assert spec and spec.loader
check = importlib.util.module_from_spec(spec)
sys.modules["steam_game_tv_check"] = check
spec.loader.exec_module(check)

DAY = "2026-12-21 19:"
SINCE = datetime(2026, 12, 21, 19, 0)
GAMES = {"thegame", "thelauncher"}
OPENED = f"{DAY}11:48.669 focus thegame[5] on desk 0x9C TheGame {{X=0,Y=0,Width=1920,Height=1200}}, event 16 ms old"


def seen(at: str, where: str, who: str = "thegame[5] 0x9C") -> str:
    return f"{DAY}{at} tv    focus {who} on {where}; on top other[1] 0x1 on tv; picture not black"


@pytest.mark.parametrize(
    ("trace", "log", "on_tv", "on_desk"),
    [
        # the owner's report: still on the desk 24 s later
        ([OPENED, seen("12:12.125", "desk")], [], 0, 1),
        # opened on the desk, moved at once
        ([OPENED, seen("11:50.000", "tv")], [], 1, 0),
        # only its opening was seen: nothing says where it stayed
        ([OPENED], [], 0, 0),
        # the owner sent it to the desk
        (
            [OPENED, seen("12:12.125", "desk")],
            [f"{DAY}12:00.000 INFO  helper[1] game screen -> desk (Ctrl+Alt+T)"],
            0,
            0,
        ),
        # moved by the owner long after: it had started on the TV
        ([OPENED, seen("11:50.000", "tv"), seen("40:00.000", "desk")], [], 1, 0),
        # the game's small launcher, and a program that is no Steam game
        (
            [
                OPENED.replace("thegame", "thelauncher").replace("1920", "835"),
                seen("12:12.125", "desk", "thelauncher[5] 0x9C"),
            ],
            [],
            0,
            0,
        ),
        ([OPENED.replace("thegame", "browser"), seen("12:12.125", "desk")], [], 0, 0),
        # before the installed helper was built
        ([OPENED.replace("19:11", "18:11")], [], 0, 0),
        (["not a trace line"], [], 0, 0),
    ],
)
def test_report(trace, log, on_tv, on_desk) -> None:
    assert check.report(trace, log, GAMES, SINCE) == {
        "steam_game_on_tv": on_tv,
        "steam_game_on_desk": on_desk,
    }


def test_games_come_from_every_steam_library(tmp_path) -> None:
    steam, other = tmp_path / "Steam", tmp_path / "Other"
    for root, name in ((steam, "One"), (other, "Two")):
        folder = root / "steamapps" / "common" / name
        folder.mkdir(parents=True)
        (folder / f"{name}.exe").touch()
    listed = str(other).replace("\\", "\\\\")
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        f'"1" {{ "path"\t\t"{listed}" }}', encoding="utf-8"
    )
    assert check.steam_games(steam) == {"one", "two"}


def test_main_prints_the_readings(tmp_path, capsys) -> None:
    assert check.main([str(tmp_path), "--steam", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "steam_game_on_tv = 0\nsteam_game_on_desk = 0\n"
