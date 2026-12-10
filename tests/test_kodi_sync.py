"""Live TV stuck with Kodi's audio out of sync is reopened by its launcher (``KodiSync``).

Pluto TV's ad breaks now and then leave Kodi's audio clock minutes away from the video's;
Kodi then logs "large audio sync error" twenty times a second over one frozen frame, for
55 minutes on 2026-12-08. Reopening the channel cleared it. The cases run through the exe's
``kodi-sync-stuck``, ``kodi-sync-plan`` and ``kodi-sync-tick`` modes against a stand-in
``kodi.log`` in ``tmp_path`` and a stand-in Kodi on a local port, so no real Kodi is touched.
"""

from __future__ import annotations

import datetime as dt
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
    "KodiSync.Stuck",
    "KodiSync.ShouldReopen",
    "KodiSync.Tail",
    "KodiSync.Reopen",
    "KodiSync.WaitFor",
    "KodiLauncher.IsPlaying",
    "KodiSync.Tick",
    "KodiSync.StuckCli",
    "KodiSync.PlanCli",
    "KodiSync.TickCli",
    "mode:kodi-sync-stuck",
    "mode:kodi-sync-plan",
    "mode:kodi-sync-tick",
)

USAGE = 254
NOW = dt.datetime(2026, 12, 8, 15, 44, 0)
CHANNEL = {"item": {"id": 345, "label": "South Park", "type": "channel"}}
MOVIE = {"item": {"id": -1, "label": "A film", "type": "movie"}}
PLAYER = [{"playerid": 1, "playertype": "internal", "type": "video"}]


def stamp(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M:%S.") + f"{t.microsecond // 1000:03d}"


def sync_lines(start: dt.datetime, seconds: float, every: float = 0.05) -> list[str]:
    """Kodi's lines while its audio is stuck: one sync error every `every` seconds."""
    lines, t = [], 0.0
    while t <= seconds:
        lines.append(
            f"{stamp(start + dt.timedelta(seconds=t))} T:20764 warning <general>: ActiveAE - large audio sync error: 213521.860492"
        )
        t += every
    return lines


def write_log(tmp_path: Path, lines: list[str]) -> Path:
    log = tmp_path / "kodi.log"
    noise = f"{stamp(NOW - dt.timedelta(minutes=5))} T:1 info <general>: CVideoPlayerVideo::OutputPicture - timeout waiting for buffer"
    log.write_text("\n".join([noise, *lines]) + "\n", encoding="utf-8")
    return log


def mode(exe: Path, *args: str, timeout: int = 30) -> int:
    """Run one of the exe's modes and return its exit code.

    The one subprocess call in this module, kept short: ``ruff format`` splits a call over
    the line length and leaves its ``noqa`` on a line ruff no longer reads it from.
    """
    return subprocess.run([str(exe), *args], check=False, timeout=timeout).returncode  # noqa: S603 - our own build


def stuck(exe: Path, log: Path, now: dt.datetime = NOW) -> int:
    at = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}"
    return mode(exe, "kodi-sync-stuck", str(log), at)


def test_twenty_seconds_of_sync_errors_is_stuck(exe, tmp_path):
    # 2026-12-08 15:43-16:36: an error every 50 ms, without end.
    assert stuck(exe, write_log(tmp_path, sync_lines(NOW - dt.timedelta(seconds=22), 22))) == 1


def test_an_ordinary_period_change_is_not_stuck(exe, tmp_path):
    # A handful of errors at an ad break (14:52-14:54 that day) is Kodi catching up.
    few = sync_lines(NOW - dt.timedelta(seconds=10), 0.3)
    assert len(few) < 10
    assert stuck(exe, write_log(tmp_path, few)) == 0


def test_errors_that_began_only_moments_ago_are_not_stuck_yet(exe, tmp_path):
    assert stuck(exe, write_log(tmp_path, sync_lines(NOW - dt.timedelta(seconds=8), 8))) == 0


def test_errors_that_stopped_are_not_stuck(exe, tmp_path):
    # The channel recovered (or was reopened) ten seconds ago.
    assert stuck(exe, write_log(tmp_path, sync_lines(NOW - dt.timedelta(seconds=40), 30))) == 0


def test_no_log_is_not_stuck(exe, tmp_path):
    assert stuck(exe, tmp_path / "missing.log") == 0


@pytest.mark.parametrize(
    "args", [(), ("log",), ("log", "yesterday"), ("log", "2026-12-08 15:44:00")]
)
def test_a_malformed_stuck_call_is_a_usage_error(exe, args):
    assert mode(exe, "kodi-sync-stuck", *args) == USAGE


@pytest.mark.parametrize(
    ("is_stuck", "since", "reopens", "expected"),
    [
        ("1", "1e300", "0", 1),  # stuck, never reopened
        ("1", "61", "2", 1),  # a minute after the last, under the limit
        ("1", "30", "1", 0),  # the last reopen's errors are still in the log
        ("1", "600", "3", 0),  # three in the window: left to a person
        ("0", "1e300", "0", 0),  # not stuck
    ],
)
def test_reopen_plan(exe, is_stuck, since, reopens, expected):
    assert mode(exe, "kodi-sync-plan", is_stuck, since, reopens) == expected


@pytest.mark.parametrize(
    "args", [(), ("2", "0", "0"), ("1", "x", "0"), ("1", "5", "-1"), ("1", "5")]
)
def test_a_malformed_plan_call_is_a_usage_error(exe, args):
    assert mode(exe, "kodi-sync-plan", *args) == USAGE


class FakeKodi:
    """Answers one JSON-RPC call per connection, as the helper makes them.

    Like Kodi 21.3 on 2026-12-09, its player takes ``close_seconds`` to close after
    ``Player.Stop``, still listed as active meanwhile, and a ``Player.Open`` that arrives
    before it has closed is answered OK and dropped. ``opens_play`` False is a channel
    that never starts again.
    """

    def __init__(self, item, close_seconds: float = 0.0, opens_play: bool = True):
        self.item, self.close_seconds, self.opens_play = item, close_seconds, opens_play
        self.playing, self.closed_at = True, 0.0
        self.calls: list[tuple[str, dict]] = []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def closing(self) -> bool:
        return time.monotonic() < self.closed_at

    def answer(self, method: str):
        if method == "Player.GetItem":
            return self.item
        if method == "Player.Stop":
            self.playing, self.closed_at = False, time.monotonic() + self.close_seconds
            return "OK"
        if method == "Player.Open":
            if not self.closing() and self.opens_play:
                self.playing = True
            return "OK"
        if method == "Player.GetActivePlayers":
            return PLAYER if self.playing or self.closing() else []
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
                reply = {"id": call["id"], "jsonrpc": "2.0", "result": self.answer(call["method"])}
                conn.sendall(json.dumps(reply, separators=(",", ":")).encode())
                conn.recv(1)  # until the helper hangs up

    def methods(self) -> list[str]:
        """The calls made, without the polls of Player.GetActivePlayers."""
        return [method for method, _ in self.calls if method != "Player.GetActivePlayers"]


@pytest.fixture
def fake():
    made: list[FakeKodi] = []

    def make(item, **kw):
        made.append(FakeKodi(item, **kw))
        return made[-1]

    yield make
    for one in made:
        one.server.close()


def stuck_now(tmp_path: Path) -> Path:
    """A log stuck up to a few seconds after now, so the exe reads it as stuck when it runs."""
    now = dt.datetime.now()
    return write_log(tmp_path, sync_lines(now - dt.timedelta(seconds=25), 28))


def tick(exe: Path, port: int, log: Path, ticks: int = 1) -> int:
    return mode(exe, "kodi-sync-tick", str(port), str(log), str(ticks), timeout=60)


def test_a_stuck_channel_is_stopped_and_opened_again(exe, fake, tmp_path):
    kodi = fake(CHANNEL)
    assert tick(exe, kodi.port, stuck_now(tmp_path)) == 1
    assert kodi.methods() == ["Player.GetItem", "Player.Stop", "Player.Open"]
    assert ("Player.Open", {"item": {"channelid": 345}}) in kodi.calls
    assert kodi.playing


def test_the_channel_is_opened_only_once_the_stuck_player_has_closed(exe, fake, tmp_path):
    # 2026-12-09 21:26: the stuck player took 1.8 s to close, the open came at 1.5 s, Kodi
    # answered OK and dropped it, and Live TV sat on Kodi's home screen until the owner
    # came back to it eight minutes later and marked it.
    kodi = fake(CHANNEL, close_seconds=2.5)
    assert tick(exe, kodi.port, stuck_now(tmp_path)) == 1
    assert kodi.playing


def test_a_channel_that_never_plays_again_is_not_counted_as_reopened(exe, fake, tmp_path):
    kodi = fake(CHANNEL, opens_play=False)
    assert tick(exe, kodi.port, stuck_now(tmp_path)) == 0
    assert kodi.methods().count("Player.Open") == 3


def test_it_is_reopened_once_while_the_old_errors_are_still_in_the_log(exe, fake, tmp_path):
    kodi = fake(CHANNEL)
    assert tick(exe, kodi.port, stuck_now(tmp_path), ticks=3) == 1
    assert kodi.methods().count("Player.Open") == 1


def test_a_video_that_is_not_a_channel_is_left_alone(exe, fake, tmp_path):
    kodi = fake(MOVIE)
    assert tick(exe, kodi.port, stuck_now(tmp_path)) == 0
    assert kodi.methods() == ["Player.GetItem"]


def test_a_playing_channel_is_not_touched(exe, fake, tmp_path):
    kodi = fake(CHANNEL)
    assert tick(exe, kodi.port, write_log(tmp_path, [])) == 0
    assert kodi.calls == []


@pytest.mark.parametrize(
    "args", [(), ("x", "log"), ("0", "log"), ("70000", "log"), ("1", "log", "0")]
)
def test_a_malformed_tick_call_is_a_usage_error(exe, args):
    assert mode(exe, "kodi-sync-tick", *args) == USAGE
