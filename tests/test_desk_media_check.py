"""`checks/desk_media.py`: the measurement behind the `desk-media` acceptance check.

It must count a desk monitor dark under something playing on the desk, and it must not pass
with nothing to test: its first version did, sampled 16 s after the last input with a game as
the media (2026-12-14).
"""

import importlib.util
import sys
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "desk_media.py"
spec = importlib.util.spec_from_file_location("desk_media_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
desk_media = importlib.util.module_from_spec(spec)
sys.modules["desk_media_check"] = desk_media
spec.loader.exec_module(desk_media)

NOW = datetime(2026, 12, 14, 23, 0, 0)
BUILT = NOW - timedelta(hours=2)
AT_DESK = "power=1 timeout=600 idle=16 media=-"
NOTHING = "app=- cells=0 game=0"


def line(ago_min: float = 5, **over) -> str:
    said = {
        "power": 1,
        "display": "on",
        "idle": 700,
        "timeout": 600,
        "app": "chrome",
        "video": 1,
        "sound": 1,
        "game": 0,
        "held": 1,
    } | over
    when = NOW - timedelta(minutes=ago_min)
    fields = (f"{k}={v}" for k, v in said.items() if v is not None)
    return f"{when:%Y-%m-%d %H:%M:%S} " + " ".join(fields)


def measure(*log: str, read: str = AT_DESK, look: str = NOTHING) -> dict[str, int]:
    return desk_media.measure(read + "\r\n", look + "\r\n", log, BUILT, NOW)


def passes(readings: dict[str, int]) -> bool:
    bounds = tomllib.loads((REPO / "checks" / "desk-media.toml").read_text(encoding="utf-8"))
    return all(
        readings[name] <= bound.get("max", float("inf"))
        and readings[name] >= bound.get("min", float("-inf"))
        for name, bound in bounds["measure"].items()
    )


def test_the_sample_that_passed_with_nothing_to_test_no_longer_does():
    readings = measure(read="power=1 timeout=600 idle=16 media=thegame")
    assert readings["standby_while_desk_media"] == 0
    assert not passes(readings)


def test_the_check_waits_for_the_minutes_only_the_owner_brings_about():
    """Not having left a video playing yet is no fail of the fix; a dark minute still is."""
    check = tomllib.loads((REPO / "checks" / "desk-media.toml").read_text(encoding="utf-8"))
    assert check["case"] == "idle_desk_video_minutes"
    assert check["measure"][check["case"]] == {"min": 10}
    assert check["case"] in measure()


# a moving picture with sound, a muted video, and a video whose picture hardly moves
@pytest.mark.parametrize("media", [{}, {"sound": 0}, {"video": 0}])
def test_media_left_playing_with_the_desk_lit_passes(media):
    readings = measure(*(line(ago, **media) for ago in range(1, 11)))
    assert readings["idle_desk_video_minutes"] == 10
    assert readings["idle_desk_video_minutes_seen_moving"] == (0 if media == {"video": 0} else 10)
    assert passes(readings)


def test_lines_of_a_helper_that_logged_no_dark_minute_under_sound_prove_nothing():
    """The ten minutes of 2026-12-15: lit, but dark ones would have left no line."""
    readings = measure(*(line(ago, video=0, held=None) for ago in range(1, 11)))
    assert readings["idle_desk_video_minutes"] == 0
    assert not passes(readings)
    assert measure(line(video=0, held=None, power=4))["standby_while_desk_media"] == 1


@pytest.mark.parametrize(
    "dark",
    [
        {"power": 4},  # the helper's DDC/CI standby
        {"power": -1, "display": "off"},  # Windows' own timeout
        {"power": 4, "sound": 0},  # a muted video
        {"power": 4, "video": 0},  # seen by its sound alone
    ],
)
def test_one_dark_minute_under_media_fails(dark):
    readings = measure(*(line(ago) for ago in range(6, 18)), line(5, **dark))
    assert readings["standby_while_desk_media"] == 1
    assert not passes(readings)


@pytest.mark.parametrize(
    "other",
    [
        {"idle": 629},  # not yet past the timeout and its grace
        {"timeout": 0},  # monitors that never time out test nothing
        {"video": 0, "sound": 0},
        {"video": 0, "app": "Discord"},  # a call
        {"game": 1, "app": "somegame"},
        {"app": "WindowsTerminal"},  # scrolling output is no video
    ],
)
def test_what_is_not_media_on_an_idle_desk_does_not_count_as_the_case(other):
    assert measure(line(**other))["idle_desk_video_minutes"] == 0


def test_an_older_helper_counts_for_the_case_and_not_for_the_fault():
    readings = measure(line(180, power=4), line(179))
    assert readings["standby_while_desk_media"] == 0
    assert readings["idle_desk_video_minutes"] == 2
    assert readings["idle_desk_video_minutes_this_helper"] == 0


@pytest.mark.parametrize(
    ("read", "look", "fault"),
    [
        ("power=4 timeout=600 idle=900 media=chrome", NOTHING, 1),
        ("power=4 timeout=600 idle=900 media=-", "app=chrome cells=900 game=0", 1),  # muted
        ("power=4 timeout=600 idle=900 media=-", NOTHING, 0),
        ("power=1 timeout=600 idle=900 media=chrome", NOTHING, 0),
        ("power=-1 timeout=0 idle=900 media=chrome", NOTHING, 0),  # no answer is no standby
    ],
)
def test_the_moment_of_the_run_counts_too(read, look, fault):
    assert measure(read=read, look=look)["standby_while_desk_media"] == fault


def test_a_helper_that_answers_otherwise_is_not_read_as_a_pass():
    with pytest.raises(ValueError, match="not a desk-blank read line"):
        measure(read="power=1 timeout=600 idle=3")
    with pytest.raises(ValueError, match="not a desk-video look line"):
        measure(look="")


def test_report_reads_the_log_and_survives_its_absence(monkeypatch, tmp_path, capsys):
    exe = tmp_path / "TvShell.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(
        desk_media, "ask", lambda _exe, mode, _arg: AT_DESK if mode == "desk-blank" else NOTHING
    )
    log = tmp_path / "desk-video.log"
    assert desk_media.main(["report", str(exe), str(log)]) == 0
    assert "idle_desk_video_minutes = 0\n" in capsys.readouterr().out
    log.write_text(line() + "\n" + "half a li", encoding="utf-8")
    assert desk_media.main(["report", str(exe), str(log)]) == 0
    assert "idle_desk_video_minutes = 1\n" in capsys.readouterr().out
