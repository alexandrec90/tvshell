"""The desk monitors' standby when idle (``DeskBlank`` in helper/TvShell.cs).

Which app holds "display required" cannot be read without admin rights, so a hold is
inferred: the monitor timeout has passed by ``Grace`` (30 s) with no input and Windows still
reports the displays on. Regression: the first version read the system execution state,
which shows only the caller's own requests, so it never saw Kodi's hold and never acted.
Regression: a video playing on the desk holds the displays on just as Kodi does, so the desk
went to standby under it (the owner, 2026-12-14). An app on the desk playing sound keeps it on.
``Lead`` (30 s) before the timeout, the desk monitors but the primary go first: the second
Dell stays lit when Windows switches the screens off.
The cases run through the exe's ``desk-blank`` mode, whose exit code is the answer.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

LEAVE, OFF, ON, OFF_EARLY = 0, 1, 2, 3
NONE, EARLY, ALL = 0, 1, 2  # what is in our standby: nothing, the desk but the primary, all
BAD = 254
TIMEOUT = 600  # the power plan's 10-minute monitor timeout
GRACE = 30
LEAD = 30
# Windows' own powercfg by absolute path, never whatever "powercfg" PATH resolves to (S607).
POWERCFG = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "powercfg.exe")

pytestmark = pytest.mark.ci_e2e

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
COVERS = (
    "DeskBlank.Plan",
    "DeskBlank.Remember",
    "DeskBlank.Recall",
    "DeskBlank.TakeOver",
    "DeskBlank.PowerRemembered",
    "DeskBlank.IsGame",
    "DeskBlank.IsOn",
    "DeskBlank.Step",
    "DeskBlank.Begin",
    "DeskBlank.After",
    "DeskBlank.EachText",
    "DeskBlank.PowerEach",
    "DeskBlank.ScreenPower",
    "DeskBlank.Cli",
    "DeskBlank.Power",
    "DeskBlank.OnePower",
    "DeskBlank.Combine",
    "DeskBlank.ParseStage",
    "DeskBlank.EarlyScreens",
    "DeskBlank.HasEarly",
    "DeskBlank.TimeoutSeconds",
    "DeskBlank.IdleSeconds",
    "mode:desk-blank",
    "DeskBlank.MediaOnDesk",
    "DeskBlank.MediaNow",
    "DeskBlank.Media",
    "DeskBlank.MainWindows",
    "DeskBlank.Chains",
    "Audio.PlayingPids",
    "Audio.Release",
    "Audio.Cli",
    "mode:audio",
)


def run(exe: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "desk-blank", *args], capture_output=True, text=True, check=False, timeout=30
    )


def plan(
    exe: Path,
    idle: float,
    stage: int,
    display_on: bool,
    game_on_desk: bool = False,
    timeout: int = TIMEOUT,
    media_on_desk: bool = False,
    has_early: bool = True,
    since_lit: float = 1e6,
) -> int:
    flags = [str(int(b)) for b in (display_on, game_on_desk, media_on_desk, has_early)]
    done = run(exe, "plan", str(idle), str(timeout), str(stage), *flags, str(since_lit))
    return done.returncode


@pytest.mark.parametrize(
    ("idle", "stage", "display_on", "game_on_desk", "expected"),
    [
        # Windows turned the displays off itself: nothing is holding them, nothing to do
        (5000, NONE, False, False, LEAVE),
        # regression, 2026-12-14: an "off" sent once Windows had cut the signal left the second
        # Dell showing half its picture until power-cycled; never then, however idle
        (TIMEOUT - LEAD, NONE, False, False, LEAVE),
        (TIMEOUT + 4, NONE, False, False, LEAVE),
        (30, NONE, True, False, LEAVE),  # someone is at the desk
        # ahead of Windows' timeout, with the signal up: the second desk monitor alone (the
        # job of host-scripts' monitor-idle-off.ps1, which raced the helper for that monitor)
        (TIMEOUT - LEAD - 1, NONE, True, False, LEAVE),
        (TIMEOUT - LEAD, NONE, True, False, OFF_EARLY),
        (TIMEOUT, NONE, True, False, OFF_EARLY),
        (TIMEOUT - LEAD, NONE, True, True, LEAVE),  # a game focused on the desk keeps it on
        # past timeout and grace and still lit: an app holds them (Kodi, a game); every desk monitor
        (TIMEOUT + GRACE - 1, EARLY, True, False, LEAVE),
        (TIMEOUT + GRACE, EARLY, True, False, OFF),
        (TIMEOUT + GRACE, NONE, True, False, OFF),
        (5000, NONE, True, False, OFF),
        (5000, NONE, True, True, LEAVE),  # a game focused on the desk keeps it on
        # the second desk monitor in standby and Windows cut the signal: nothing more to send
        (5000, EARLY, False, False, LEAVE),
        # all in standby
        (5000, ALL, True, False, LEAVE),  # still idle: nothing to send
        (5000, ALL, False, False, LEAVE),  # Windows cut the signal meanwhile: still nobody here
        # input at the desk (keyboard, mouse or controller), the signal up or coming back
        (1, ALL, True, False, ON),
        (1, ALL, False, False, ON),
        (1, EARLY, True, False, ON),
        (1, EARLY, False, False, ON),
    ],
)
def test_plan(exe, idle, stage, display_on, game_on_desk, expected):
    assert plan(exe, idle, stage, display_on, game_on_desk) == expected


@pytest.mark.parametrize(
    ("idle", "stage", "since_lit", "expected"),
    [
        # regression, 2026-12-20, 12-22 and 12-23: Windows' idle clock runs on through a sleep, so
        # both Dells were ordered to standby within a second of the PC waking, in front of the owner
        (5000, NONE, 0.3, LEAVE),
        (5000, NONE, TIMEOUT - LEAD - 1, LEAVE),
        # nobody came after all: the desk goes dark a whole timeout after it was lit
        (5000, NONE, TIMEOUT - LEAD, OFF_EARLY),
        (5000, NONE, TIMEOUT + GRACE, OFF),
        (5000, EARLY, 0.3, LEAVE),
        (5000, ALL, 0.3, LEAVE),  # displays lit again with nobody there: ours stay in standby
        (1, ALL, 0.3, ON),  # and somebody there wakes them at once
        (30, NONE, 5000, LEAVE),  # a long-lit desk with somebody at it
    ],
)
def test_the_displays_just_lit_start_the_idle_time_again(exe, idle, stage, since_lit, expected):
    assert plan(exe, idle, stage, display_on=True, since_lit=since_lit) == expected


def test_with_one_desk_monitor_nothing_goes_ahead_of_windows(exe):
    # The primary is left to Windows' own timeout: a DDC "off" to it once its signal was cut
    # left it cycling its colour self-test (2026-12-11).
    assert plan(exe, TIMEOUT - LEAD, NONE, display_on=True, has_early=False) == LEAVE
    assert plan(exe, TIMEOUT + GRACE, NONE, display_on=True, has_early=False) == OFF


def test_media_playing_on_the_desk_keeps_it_on(exe):
    assert plan(exe, 5000, NONE, display_on=True, media_on_desk=True) == LEAVE
    assert plan(exe, 5000, NONE, display_on=True, media_on_desk=False) == OFF
    # nor does the second desk monitor go ahead of Windows under it
    assert plan(exe, TIMEOUT - LEAD, NONE, display_on=True, media_on_desk=True) == LEAVE
    # and it never holds back the wake of a desk already in standby
    assert plan(exe, 1, ALL, display_on=True, media_on_desk=True) == ON


def test_media_starting_after_the_early_standby_brings_the_second_monitor_back(exe):
    assert plan(exe, TIMEOUT, EARLY, display_on=True, media_on_desk=True) == ON
    assert plan(exe, 5000, EARLY, display_on=True, media_on_desk=True) == ON
    # but nothing is sent once Windows has cut the signal
    assert plan(exe, 5000, EARLY, display_on=False, media_on_desk=True) == LEAVE


# The process table of a desk browser (10, its audio service 11), the TV's browser (20, its audio
# service 21) and Kodi (32) under its launcher (31) under Steam (30), which has a desk window.
TABLE = ("10:1:100", "11:10:110", "20:1:100", "21:20:110", "30:1:50", "31:30:60", "32:31:70")


@pytest.mark.parametrize(
    ("playing", "desk", "windowed", "table", "found"),
    [
        ("11", "10,30", "10,20,30,32", TABLE, 10),  # a video in the desk's browser
        ("10", "10,30", "10,20,30,32", TABLE, 10),  # an app playing from its own process
        ("21", "10,30", "10,20,30,32", TABLE, 0),  # YouTube on the TV
        ("32", "10,30", "10,20,30,32", TABLE, 0),  # Kodi on the TV is not Steam's desk window
        ("21,11", "10", "10,20", TABLE, 10),  # both at once: the desk's counts
        ("0", "10", "10", TABLE, 0),  # Windows' own sounds
        ("-", "10", "10", TABLE, 0),  # nothing playing
        ("11", "-", "10", TABLE, 0),  # the browser is minimised
        ("11", "10", "10", ("10:1:200", "11:10:110"), 0),  # the parent's id was reused
        ("14", "10", "10", ("10:1:1", "12:10:2", "13:12:3", "14:13:4"), 0),  # three levels up
        ("99", "10", "10", TABLE, 0),  # a process already gone
    ],
)
def test_which_playing_process_is_on_the_desk(exe, playing, desk, windowed, table, found):
    done = run(exe, "media", playing, desk, windowed, *table)
    assert (done.returncode, done.stdout.strip()) == (0, f"found={found}")


def test_the_live_audio_sessions_are_listed(exe):
    # Read-only. A runner may have no audio service: that is exit 1 and an error line, no crash.
    done = subprocess.run(  # noqa: S603 - our own build
        [str(exe), "audio", "playing"], capture_output=True, text=True, check=False, timeout=30
    )
    assert done.returncode in (0, 1), done.stdout + done.stderr
    shape = r"\d+ .+" if done.returncode == 0 else r"error .+"
    assert all(re.fullmatch(shape, line) for line in done.stdout.splitlines()), done.stdout
    bad = subprocess.run([str(exe), "audio"], check=False, timeout=30)  # noqa: S603 - our own build
    assert bad.returncode == BAD


def test_a_never_timeout_never_blanks_and_wakes_a_blanked_desk(exe):
    # The power plan set to never turn the monitor off, or the tray toggle off (which passes 0).
    assert plan(exe, 5000, NONE, display_on=True, timeout=0) == LEAVE
    assert plan(exe, 5000, ALL, display_on=True, timeout=0) == ON
    assert plan(exe, 5000, EARLY, display_on=True, timeout=0) == ON


@pytest.mark.parametrize(
    "args",
    [
        ("plan", "x", "600", "0", "1", "0", "0", "1", "9"),
        ("plan", "5", "600", "0", "2", "0", "0", "1", "9"),
        ("plan", "5", "600", "3", "1", "0", "0", "1", "9"),  # no such stage
        ("plan", "5", "600", "0", "1", "0", "0", "1", "x"),
        ("plan", "5", "600", "0", "1", "0", "0", "1"),
        ("media", "x", "-", "-"),
        ("media", "1", "-", "-", "1:2"),
        ("media", "1", "-"),
        ("display-state", "x"),
        ("nope",),
        (),
    ],
)
def test_bad_arguments(exe, args):
    assert run(exe, *args).returncode == BAD


@pytest.mark.parametrize(("state", "on"), [("0", 0), ("1", 1), ("2", 0)])  # off, on, dimmed
def test_display_state(exe, state, on):
    assert run(exe, "display-state", state).returncode == on


@pytest.mark.parametrize(
    ("path", "name", "configured", "expected"),
    [
        (r"D:\SteamLibrary\steamapps\common\Some Game\somegame.exe", "somegame", "-", 1),
        (r"C:\Program Files (x86)\Steam\STEAMAPPS\common\Other Game\other.exe", "other", "-", 1),
        (r"C:\Games\Somewhere\thegame.exe", "thegame", "thegame", 1),  # game.cfg's process
        (r"C:\Games\Somewhere\thegame.exe", "TheGame", "thegame", 1),  # any case
        (r"C:\Program Files (x86)\Steam\steam.exe", "steam", "-", 0),  # the client is no game
        (r"C:\Program Files\Kodi\kodi.exe", "kodi", "thegame", 0),
        ("-", "explorer", "-", 0),  # a process whose path is unreadable
    ],
)
def test_is_game(exe, path, name, configured, expected):
    assert run(exe, "game", path, name, configured).returncode == expected


# Step against scripted DDC replies: an off sets standby (one reply); On sets on, then reads
# back (two replies: the set, the read). 1 = done / reads on, -1 = refused, 4 = standby.
# `early` is which monitors each call went to: 1 the desk but the primary, 0 every desk monitor.
@pytest.mark.parametrize(
    ("act", "stage", "replies", "left", "early"),
    [
        (OFF_EARLY, NONE, ["1"], EARLY, "1"),
        (OFF_EARLY, NONE, ["-1"], NONE, "1"),  # a monitor without DDC/CI simply stays on
        (OFF, NONE, ["1"], ALL, "0"),
        (OFF, EARLY, ["1"], ALL, "0"),  # held on: the primary joins the second
        (OFF, EARLY, ["-1"], EARLY, "0"),
        (OFF, NONE, ["-1"], NONE, "0"),
        (ON, ALL, ["1", "1"], NONE, "0,0"),
        # the wake goes only to what went to standby: the primary was left to Windows
        (ON, EARLY, ["1", "1"], NONE, "1,1"),
        (ON, ALL, ["1", "-1"], ALL, "0,0"),  # unconfirmed wake: still in standby, retried next tick
        (ON, EARLY, ["1", "4"], EARLY, "1,1"),  # reads back as standby: retried
        (LEAVE, ALL, ["1"], ALL, ""),
        (LEAVE, NONE, ["1"], NONE, ""),
    ],
)
def test_step(exe, act, stage, replies, left, early):
    done = run(exe, "step", str(act), str(stage), *replies)
    assert done.returncode == left, done.stdout
    assert done.stdout.strip() == f"early={early}"


# `checks/desk_replaced.py` counts a desk left dark from this line: a refused wake wrote nothing, so
# with the TV holding the displays on a Dell that stayed dark was never seen.
@pytest.mark.parametrize(
    ("reads", "left", "said"),
    [
        (["-1", "4", "-1"], ALL, ["waking"]),  # refused and retried: said once
        (["-1", "1"], NONE, ["waking", "back on"]),
        (["1", "1"], NONE, ["waking", "back on", "waking", "back on"]),  # two wakes
    ],
)
def test_a_wake_is_logged_as_it_starts_and_not_at_each_retry(exe, reads, left, said):
    command = [str(exe), "desk-blank", "wakes", *reads]
    with subprocess.Popen(command) as helper:  # noqa: S603 - our own build
        assert helper.wait(timeout=30) == left
    log = Path(os.environ["LOCALAPPDATA"]) / "TvShell" / "tvshell.log"
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()[-2000:]
    words = {
        "input or media at the desk -> waking the desk monitors in standby": "waking",
        "input or media at the desk -> desk monitor back on": "back on",
    }
    mine = [line.partition(f" desk-blank[{helper.pid}] ")[2] for line in lines]
    assert [words[message] for message in mine if message in words] == said


# Regression, 2026-12-25: a deploy killed the helper with the second Dell in standby, the next
# helper started from "nothing in standby", and the owner came back to that Dell dark.
@pytest.mark.parametrize("stage", [EARLY, ALL])
def test_the_next_helper_wakes_what_the_killed_one_left_in_standby(exe, tmp_path, stage):
    kept = tmp_path / "desk-standby.txt"
    # killed at the worst moment, as the command goes out: the standby is on disk by then
    assert run(exe, "standby-killed", str(kept), str(int(stage == EARLY))).returncode == 9
    recalled = run(exe, "take-over", str(kept), "1").returncode
    assert recalled == stage
    # and a third helper, should that one be replaced before anybody is back
    assert run(exe, "take-over", str(kept), "1").returncode == stage
    # still nobody there and the screens off: nothing is sent; at the first input, the wake
    assert plan(exe, 5000, recalled, display_on=False) == LEAVE
    assert plan(exe, 1, recalled, display_on=False) == ON
    # once woken there is nothing left to take over
    assert run(exe, "remember", str(kept), str(NONE)).returncode == 0
    assert run(exe, "recall", str(kept), "1").returncode == NONE


@pytest.mark.parametrize(
    ("text", "has_early", "stage"),
    [
        (None, "1", NONE),  # the first helper that remembers
        ("", "1", NONE),  # killed as it wrote
        ("x", "1", NONE),
        ("7", "1", NONE),
        ("1", "0", NONE),  # the second desk monitor is gone: nothing would ever answer the wake
        ("2", "0", ALL),
        ("2\r\n", "1", ALL),
    ],
)
def test_recall(exe, tmp_path, text, has_early, stage):
    kept = tmp_path / "desk-standby.txt"
    if text is not None:
        kept.write_text(text, encoding="utf-8")
    assert run(exe, "recall", str(kept), has_early).returncode == stage


def test_a_standby_that_cannot_be_saved_is_no_crash(exe, tmp_path):
    assert run(exe, "remember", str(tmp_path / "missing" / "f.txt"), "1").returncode == 0
    assert run(exe, "remember", str(tmp_path / "f.txt"), "3").returncode == BAD
    assert run(exe, "recall", str(tmp_path / "f.txt"), "x").returncode == BAD


SLOW_MS = 3000  # one DDC/CI call while a monitor wakes from standby


def begin(exe: Path, act: int, stage: int, *replies: str) -> tuple[int, dict[str, int]]:
    done = run(exe, "begin", str(act), str(stage), str(SLOW_MS), *replies)
    said = {k: int(v) for k, v in re.findall(r"(\w+)=(-?\d+)", done.stdout)}
    return done.returncode, said


# Regression, 2026-12-13: waking the Dells from DDC/CI standby held the helper's thread 19.7 s
# inside Step, and a focus change reached the helper 11 s late (an ERROR). Begin returns at
# once and the DDC/CI calls run on a worker; the outcome is Step's, delivered when it is done.
@pytest.mark.parametrize(
    ("act", "stage", "replies", "left"),
    [
        (ON, ALL, ["1", "1"], NONE),
        (ON, ALL, ["1", "4"], ALL),  # unconfirmed wake: still in standby, retried next tick
        (OFF, NONE, ["1"], ALL),
        (OFF, NONE, ["-1"], NONE),
        (OFF_EARLY, NONE, ["1"], EARLY),
    ],
)
def test_begin_returns_before_a_slow_monitor_answers(exe, act, stage, replies, left):
    code, said = begin(exe, act, stage, *replies)
    assert code == left, said
    assert said["started"] == 1
    assert said["returned_ms"] < SLOW_MS // 3, said  # the caller's thread is never held
    assert said["second"] == 0, said  # one step at a time: the next tick does not pile on
    assert said["third"] == 1, said  # and the worker is free again once it is done


def test_begin_starts_nothing_to_leave(exe):
    code, said = begin(exe, LEAVE, ALL, "1")
    assert (code, said["started"], said["second"]) == (ALL, 0, 0)


@pytest.mark.parametrize(
    "args",
    [
        ("begin", "4", "0", "0", "1"),
        ("begin", "1", "3", "0", "1"),
        ("begin", "1", "0", "x", "1"),
        ("begin", "1", "0", "0"),
    ],
)
def test_begin_bad_arguments(exe, args):
    assert run(exe, *args).returncode == BAD


@pytest.mark.parametrize(
    "args",
    [("step", "4", "0", "1"), ("step", "1", "3", "1"), ("step", "1", "0", "x"), ("step", "1", "0")],
)
def test_step_bad_arguments(exe, args):
    assert run(exe, *args).returncode == BAD


# Regression, 2026-12-16: "desk monitor to standby" was logged when ANY monitor took the command
# and "back on" when every one that ANSWERED read on, so one Dell of the two left lit, or dark and
# silent, was in no log line. After reads each one, and sends the wake again to a straggler.
@pytest.mark.parametrize(
    ("was", "left", "readings", "sent", "said"),
    [
        (NONE, ALL, ["4,4"], 0, "standby: DISPLAY1=4,DISPLAY2=4"),
        (EARLY, ALL, ["1,4", "4,4"], 0, "standby: DISPLAY1=4,DISPLAY2=4"),  # one takes longer
        (EARLY, ALL, ["4,1"], 0, "standby: DISPLAY1=4,DISPLAY2=1"),  # one stayed lit
        (NONE, ALL, ["4,-1"], 0, "standby: DISPLAY1=4,DISPLAY2=-1"),  # silent is no proof
        (NONE, ALL, ["4,1", "moot"], 0, None),  # somebody came back meanwhile
        (ALL, NONE, ["1,1"], 0, "wake: DISPLAY1=1,DISPLAY2=1"),
        (ALL, NONE, ["1,-1", "1,4", "1,1"], 2, "wake: DISPLAY1=1,DISPLAY2=1"),
        (ALL, NONE, ["1,-1"], 4, "wake: DISPLAY1=1,DISPLAY2=-1"),  # silent to the end
        # nothing to read: a refused standby, an unconfirmed wake, the second Dell alone
        (NONE, NONE, ["1,1"], 0, None),
        (ALL, ALL, ["1,1"], 0, None),
        (NONE, EARLY, ["1,4"], 0, None),
        (EARLY, NONE, ["1,1"], 0, None),
    ],
)
def test_each_monitor_is_read_back_after_a_standby_and_a_wake(exe, was, left, readings, sent, said):
    done = run(exe, "after", str(was), str(left), *readings)
    line = f"desk monitors after the {said}" if said else "-"
    assert (done.returncode, done.stdout.strip()) == (0, f"sent={sent} said={line}")


@pytest.mark.parametrize("args", [("after", "3", "0", "1"), ("after", "0", "2", "x"), ("after",)])
def test_after_bad_arguments(exe, args):
    assert run(exe, *args).returncode == BAD


# Every desk monitor is switched, not only the primary one (a second desk monitor stayed lit).
# A set: 1 done, -1 refused. A read: the monitor's power mode, -1 no answer. 255 is -1.
@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (("set", "1", "1"), 1),
        (("set", "-1", "1"), 1),  # one monitor without DDC/CI: the other still sleeps
        (("set", "-1", "-1"), 255),
        (("set",), 255),  # no desk monitor at all
        (("read", "1", "1"), 1),
        (("read", "1", "4"), 4),  # one still in standby: the wake is not done
        (("read", "4", "1"), 4),
        (("read", "-1", "1"), 1),  # a monitor that does not answer is not waited for
        (("read", "-1", "-1"), 255),
        (("read",), 255),
    ],
)
def test_combine(exe, args, expected):
    assert run(exe, "combine", *args).returncode == expected


def test_combine_bad_arguments(exe):
    assert run(exe, "combine", "read", "x").returncode == BAD
    assert run(exe, "combine", "nope", "1").returncode == BAD


def test_read_reports_the_live_inputs(exe):
    # Read-only: queries the desk monitor's power state, the power plan and the idle clock, and
    # sets nothing. The monitor answering DDC/CI depends on the monitor (and on Windows having
    # its signal on), so either outcome passes, but a reply must be a real power mode.
    done = run(exe, "read")
    assert done.returncode in (0, 255), done.stdout + done.stderr
    found = re.fullmatch(
        r"power=(-?\d+) timeout=(\d+) idle=(\d+) media=\S+"
        r" desk=(\d+) early=(\d+) has_early=([01]) each=(\S+)",
        done.stdout.strip(),
    )
    assert found, done.stdout
    each = re.findall(r"DISPLAY\d+=-?\d+", found.group(7))
    assert len(each) == int(found.group(4)), done.stdout  # every desk monitor, answering or not
    assert (done.returncode == 0) == (1 <= int(found.group(1)) <= 5)
    # The monitors that go ahead of Windows are the desk's, less the primary when it is one.
    desk, early = int(found.group(4)), int(found.group(5))
    assert early in (desk, desk - 1), done.stdout
    assert found.group(6) == str(int(early > 0))
    query = subprocess.run(  # noqa: S603 - Windows' powercfg by absolute path, fixed arguments
        [POWERCFG, "/q", "SCHEME_CURRENT", "SUB_VIDEO", "VIDEOIDLE"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    ac = re.search(r"Current AC Power Setting Index: 0x([0-9a-fA-F]+)", query.stdout)
    assert ac, query.stdout
    assert int(found.group(2)) == int(ac.group(1), 16)
