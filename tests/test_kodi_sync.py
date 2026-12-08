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
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci_e2e

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
COVERS = (
    "KodiSync.Stuck",
    "KodiSync.ShouldReopen",
    "KodiSync.Tail",
    "KodiSync.Reopen",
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


def stamp(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M:%S.") + f"{t.microsecond // 1000:03d}"


def sync_lines(start: dt.datetime, seconds: float, every: float = 0.05) -> list[str]:
    """Kodi's lines while its audio is stuck: one sync error every `every` seconds."""
    lines, t = [], 0.0
    while t <= seconds:
        lines.append(f"{stamp(start + dt.timedelta(seconds=t))} T:20764 warning <general>: ActiveAE - large audio sync error: 213521.860492")
        t += every
    return lines


def write_log(tmp_path: Path, lines: list[str]) -> Path:
    log = tmp_path / "kodi.log"
    noise = f"{stamp(NOW - dt.timedelta(minutes=5))} T:1 info <general>: CVideoPlayerVideo::OutputPicture - timeout waiting for buffer"
    log.write_text("\n".join([noise, *lines]) + "\n", encoding="utf-8")
    return log


def stuck(exe: Path, log: Path, now: dt.datetime = NOW) -> int:
    at = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}"
    return subprocess.run([str(exe), "kodi-sync-stuck", str(log), at], check=False, timeout=30).returncode  # noqa: S603 - our own build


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


@pytest.mark.parametrize("args", [(), ("log",), ("log", "yesterday"), ("log", "2026-12-08 15:44:00")])
def test_a_malformed_stuck_call_is_a_usage_error(exe, args):
    assert subprocess.run([str(exe), "kodi-sync-stuck", *args], check=False, timeout=30).returncode == USAGE  # noqa: S603 - our own build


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
    done = subprocess.run([str(exe), "kodi-sync-plan", is_stuck, since, reopens], check=False, timeout=30)  # noqa: S603 - our own build
    assert done.returncode == expected


@pytest.mark.parametrize("args", [(), ("2", "0", "0"), ("1", "x", "0"), ("1", "5", "-1"), ("1", "5")])
def test_a_malformed_plan_call_is_a_usage_error(exe, args):
    assert subprocess.run([str(exe), "kodi-sync-plan", *args], check=False, timeout=30).returncode == USAGE  # noqa: S603 - our own build


class FakeKodi:
    """Answers one JSON-RPC call per connection, as the helper makes them."""

    def __init__(self, item):
        self.answers = {"Player.GetItem": item, "Player.Stop": "OK", "Player.Open": "OK"}
        self.calls: list[tuple[str, dict]] = []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                call = json.loads(conn.recv(65536))
                self.calls.append((call["method"], call["params"]))
                reply = {"id": call["id"], "jsonrpc": "2.0", "result": self.answers[call["method"]]}
                conn.sendall(json.dumps(reply, separators=(",", ":")).encode())
                conn.recv(1)  # until the helper hangs up


@pytest.fixture
def fake():
    made: list[FakeKodi] = []

    def make(item):
        made.append(FakeKodi(item))
        return made[-1]

    yield make
    for one in made:
        one.server.close()


def stuck_now(tmp_path: Path) -> Path:
    """A log stuck up to a few seconds after now, so the exe reads it as stuck when it runs."""
    now = dt.datetime.now()
    return write_log(tmp_path, sync_lines(now - dt.timedelta(seconds=25), 28))


def tick(exe: Path, port: int, log: Path, ticks: int = 1) -> int:
    done = subprocess.run([str(exe), "kodi-sync-tick", str(port), str(log), str(ticks)], check=False, timeout=60)  # noqa: S603 - our own build
    return done.returncode


def test_a_stuck_channel_is_stopped_and_opened_again(exe, fake, tmp_path):
    kodi = fake(CHANNEL)
    assert tick(exe, kodi.port, stuck_now(tmp_path)) == 1
    assert [method for method, _ in kodi.calls] == ["Player.GetItem", "Player.Stop", "Player.Open"]
    assert kodi.calls[-1][1] == {"item": {"channelid": 345}}


def test_it_is_reopened_once_while_the_old_errors_are_still_in_the_log(exe, fake, tmp_path):
    kodi = fake(CHANNEL)
    assert tick(exe, kodi.port, stuck_now(tmp_path), ticks=3) == 1
    assert [method for method, _ in kodi.calls].count("Player.Open") == 1


def test_a_video_that_is_not_a_channel_is_left_alone(exe, fake, tmp_path):
    kodi = fake(MOVIE)
    assert tick(exe, kodi.port, stuck_now(tmp_path)) == 0
    assert [method for method, _ in kodi.calls] == ["Player.GetItem"]


def test_a_playing_channel_is_not_touched(exe, fake, tmp_path):
    kodi = fake(CHANNEL)
    assert tick(exe, kodi.port, write_log(tmp_path, [])) == 0
    assert kodi.calls == []


@pytest.mark.parametrize("args", [(), ("x", "log"), ("0", "log"), ("70000", "log"), ("1", "log", "0")])
def test_a_malformed_tick_call_is_a_usage_error(exe, args):
    assert subprocess.run([str(exe), "kodi-sync-tick", *args], check=False, timeout=30).returncode == USAGE  # noqa: S603 - our own build
