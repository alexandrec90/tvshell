"""What plays on Tubi and Prime Video, written down once a minute (``TvWatch``).

Regression (2026-12-25): the `tubi-prime` check counted a tile's app left open as watched, so
Prime Video on its sign-in, or a blank Tubi film, would have passed. Run through ``tv-watch``
against a stand-in Kodi, so no real one is touched.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
from pathlib import Path

import pytest

COVERS = (
    "DeskBlank.Sounds",
    "KodiLauncher.VideoPlayer",
    "TvWatch.TubiFilm",
    "TvWatch.IsPrime",
    "TvWatch.Position",
    "TvWatch.Sample",
    "TvWatch.Tubi",
    "TvWatch.Prime",
    "TvWatch.Tick",
    "TvWatch.Cli",
    "mode:tv-watch",
)
BAD = 254
VIDEO = {"playerid": 1, "playertype": "internal", "type": "video"}
AUDIO = {"playerid": 0, "playertype": "internal", "type": "audio"}
FILM = {"file": "plugin://plugin.video.amazon-test/?asin=B0&mode=PlayVideo"}
STREAM = {"file": "x", "mediapath": "http://127.0.0.1:5/t/mpd/https%3A%2F%2Fa.aiv-cdn.net%2F1.mpd"}
CHANNEL = {"file": "pvr://channels/tv/All/1.pvr", "mediapath": "http://pluto.example/1.m3u8"}


class FakeKodi:
    """A Kodi with one item open, its position `step` milliseconds further at each reading."""

    def __init__(self, player, item, step):
        self.player, self.item, self.step = player, item, step
        self.at = 3_599_500  # so a step also crosses into the next hour
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = str(self.server.getsockname()[1])
        threading.Thread(target=self.serve, daemon=True).start()

    def answer(self, method):
        if method == "Player.GetActivePlayers":
            return [self.player] if self.player else []
        if method == "Player.GetItem":
            return {"item": {"label": "A film", "type": "movie", **self.item}}
        self.at += self.step
        seconds, ms = divmod(self.at, 1000)
        time = {"hours": seconds // 3600, "milliseconds": ms}
        return {"time": {**time, "minutes": seconds // 60 % 60, "seconds": seconds % 60}}

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                call = json.loads(conn.recv(65536))
                said = {"id": call["id"], "jsonrpc": "2.0", "result": self.answer(call["method"])}
                conn.sendall(json.dumps(said, separators=(",", ":")).encode())


@pytest.fixture
def kodi():
    made = []

    def make(player, item, step):
        made.append(FakeKodi(player, item, step))
        return made[-1]

    yield make
    for one in made:
        one.server.close()


def run(exe: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "tv-watch", *args], capture_output=True, text=True, check=False, timeout=60
    )


@pytest.mark.parametrize(
    ("title", "film"),
    [
        # the titles Tubi's window really had, 2026-12-25
        ("ott-vizio.tubitv.com/ott/player/100003987 - Google Chrome", "100003987"),
        ("ott-vizio.tubitv.com/ott/player/694398?detailPlay=true - Google Chrome", "694398"),
        ("ott-vizio.tubitv.com/video/694398/central-intelligence - Google Chrome", "-"),
        ("ott-vizio.tubitv.com - Google Chrome", "-"),
        ("", "-"),
    ],
)
def test_only_the_player_page_is_a_film(exe, title, film):
    done = run(exe, "film", title)
    assert (done.returncode, done.stdout.strip()) == (0, f"film={film}")


@pytest.mark.parametrize(
    ("player", "item", "step", "said"),
    [
        (VIDEO, FILM, 700, "service=prime playing=1 title=-"),
        (VIDEO, STREAM, 700, "service=prime playing=1 title=-"),
        (VIDEO, FILM, 0, "service=prime playing=0 title=-"),  # paused, or stuck loading
        (VIDEO, CHANNEL, 700, "-"),  # Live TV
        (AUDIO, FILM, 700, "-"),
        (None, FILM, 700, "-"),  # the sign-in, an error, the add-on's own menus
    ],
)
def test_prime_video_plays_only_while_its_position_moves(exe, kodi, player, item, step, said):
    done = run(exe, "prime", kodi(player, item, step).port, "10")
    assert (done.returncode, done.stdout.strip()) == (0, said)


def test_a_tick_writes_one_line_a_minute(exe, kodi, tmp_path):
    assert run(exe, "tick", str(tmp_path), kodi(VIDEO, FILM, 700).port).returncode == 0
    lines = (tmp_path / "tv-watch.log").read_text(encoding="utf-8").splitlines()
    # a film open on this PC's own Tubi may add its line
    prime = [line for line in lines if "service=prime" in line]
    assert len(prime) == 1
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d service=prime playing=1 title=-", prime[0])


def test_a_process_playing_nothing_makes_no_sound(exe):
    assert run(exe, "sounds", str(os.getpid())).returncode == 0


def test_no_tubi_browser_of_this_exe_is_no_film(exe):
    # the exe under test has its own profile folder, so the owner's Tubi is not its
    assert run(exe, "tubi").stdout.strip() == "-"


@pytest.mark.parametrize("args", [(), ("nope",), ("film",), ("sounds", "x"), ("prime", "x", "1")])
def test_bad_arguments(exe, args):
    assert run(exe, *args).returncode == BAD
