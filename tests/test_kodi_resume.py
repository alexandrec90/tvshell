"""Live TV's launcher resumes the last channel once Kodi has started (``ResumeChannel``).

On 2026-12-10 Kodi crashed at 12:40:55 and its launcher restarted it, then sent
``Player.Open`` for channel 345 every 6 s. Kodi answered each OK and asked the IPTV add-on
for the stream, but the channel's add-on had not resolved it within 6 s, and every new open
cancelled the one before. All 15 were spent by 12:42:34, Live TV sat on Kodi's home screen,
and Kodi played the channel at 12:43:04, from opens still queued. The cases run the exe's
``kodi-resume`` mode against a stand-in Kodi on a local port, so no real Kodi is touched.
"""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci_e2e

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
COVERS = (
    "KodiLauncher.ResumeChannel",
    "KodiLauncher.ResumeCli",
    "KodiLauncher.LastChannel",
    "mode:kodi-resume",
)

USAGE = 254
CHANNELS = {
    "channels": [
        {"channelid": 12, "label": "News", "lastplayed": "2026-12-09 20:00:00"},
        {"channelid": 345, "label": "South Park", "lastplayed": "2026-12-10 12:40:00"},
    ]
}
NOT_READY = {"code": -32100, "message": "Failed to execute method."}


class FakeKodi:
    """Answers one JSON-RPC call per connection, as the helper makes them.

    Like Kodi 21.3, an accepted ``Player.Open`` plays only once the channel's add-on has
    resolved its stream, ``resolve_seconds`` later, and a ``Player.Open`` sent meanwhile
    cancels the pending one and starts it over. ``refused`` opens are answered with an error,
    as Kodi does before its channels are ready; ``loaded_after`` lookups of the channels find
    none; ``never_plays`` is a channel whose stream never resolves.
    """

    def __init__(
        self,
        resolve_seconds: float = 0.0,
        refused: int = 0,
        loaded_after: int = 0,
        never_plays: bool = False,
    ):
        self.resolve_seconds, self.refused, self.loaded_after = (
            resolve_seconds,
            refused,
            loaded_after,
        )
        self.never_plays = never_plays
        self.plays_at: float | None = None
        self.calls: list[tuple[str, dict]] = []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def playing(self) -> bool:
        return self.plays_at is not None and time.monotonic() >= self.plays_at

    def answer(self, method: str) -> tuple[str, object]:
        if method == "PVR.GetChannels":
            if self.loaded_after > 0:
                self.loaded_after -= 1
                return "result", {"channels": []}
            return "result", CHANNELS
        if method == "Player.Open":
            if self.refused > 0:
                self.refused -= 1
                return "error", NOT_READY
            if not self.never_plays:
                self.plays_at = time.monotonic() + self.resolve_seconds
            return "result", "OK"
        if method == "Player.GetActivePlayers":
            players = [{"playerid": 1, "playertype": "internal", "type": "video"}]
            return "result", players if self.playing() else []
        raise AssertionError(method)

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                call = json.loads(conn.recv(65536))
                self.calls.append((call["method"], call["params"]))
                key, value = self.answer(call["method"])
                reply = {"id": call["id"], "jsonrpc": "2.0", key: value}
                conn.sendall(json.dumps(reply, separators=(",", ":")).encode())
                conn.recv(1)  # until the helper hangs up

    def opens(self) -> list[dict]:
        return [params for method, params in self.calls if method == "Player.Open"]


@pytest.fixture
def fake():
    made: list[FakeKodi] = []

    def make(**kw):
        made.append(FakeKodi(**kw))
        return made[-1]

    yield make
    for one in made:
        one.server.close()


def mode(exe: Path, *args: str, timeout: int = 90) -> int:
    """Run one of the exe's modes and return its exit code."""
    return subprocess.run([str(exe), *args], check=False, timeout=timeout).returncode  # noqa: S603 - our own build


def test_a_channel_slow_to_resolve_is_opened_once_and_plays(exe, fake):
    # 2026-12-10 12:41: the resolve outlasted the 6 s between opens, and none ever played.
    kodi = fake(resolve_seconds=8)
    assert mode(exe, "kodi-resume", str(kodi.port)) == 1
    assert kodi.opens() == [{"item": {"channelid": 345}}]
    assert kodi.playing()


def test_the_last_watched_channel_is_the_one_opened(exe, fake):
    kodi = fake()
    assert mode(exe, "kodi-resume", str(kodi.port)) == 1
    assert kodi.opens() == [{"item": {"channelid": 345}}]


def test_channels_not_loaded_yet_are_looked_up_again(exe, fake):
    kodi = fake(loaded_after=2)
    assert mode(exe, "kodi-resume", str(kodi.port)) == 1
    assert len(kodi.opens()) == 1


def test_an_open_kodi_refused_is_sent_again(exe, fake):
    kodi = fake(refused=1)
    assert mode(exe, "kodi-resume", str(kodi.port)) == 1
    assert len(kodi.opens()) == 2


def test_a_channel_that_never_plays_is_given_up_after_its_opens(exe, fake):
    kodi = fake(never_plays=True)
    assert mode(exe, "kodi-resume", str(kodi.port), "1000", "2") == 0
    assert len(kodi.opens()) == 2


def test_nothing_is_opened_over_a_channel_already_playing(exe, fake):
    kodi = fake()
    kodi.plays_at = time.monotonic()
    assert mode(exe, "kodi-resume", str(kodi.port)) == 1
    assert kodi.opens() == []


@pytest.mark.parametrize(
    "args",
    [(), ("x",), ("0",), ("70000",), ("1", "1000"), ("1", "x", "2"), ("1", "1000", "0")],
)
def test_a_malformed_resume_call_is_a_usage_error(exe, args):
    assert mode(exe, "kodi-resume", *args) == USAGE
