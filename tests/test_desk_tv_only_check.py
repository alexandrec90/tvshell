"""`checks/desk_tv_only.py`: the measurement behind the `desk-tv-only` acceptance check.

It must count a standby only when every desk monitor read as in standby and then as on, see a
monitor left lit under the TV or dark under somebody, and take nothing else for either.
Regressions: it counted the helper's "to standby" line, which one Dell of the two is enough for
(the checker, 2026-12-16), and a standby with nothing playing on the TV (the checker, 2026-12-27).
"""

import importlib.util
import sys
import tomllib
from datetime import datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "desk_tv_only.py"
spec = importlib.util.spec_from_file_location("desk_tv_only_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
check = importlib.util.module_from_spec(spec)
sys.modules["desk_tv_only_check"] = check
spec.loader.exec_module(check)

EPOCH = datetime(2026, 12, 14, 0, 0, 0)


def line(message: str, at: str = "16:00:00.000", level: str = "INFO ") -> str:
    return f"2026-12-14 {at} {level} helper[30032] {message}\n"


def live(idle: int, *each: int, media: str = "-", timeout: int = 600) -> str:
    """What `desk-blank read` prints, with each desk monitor's power state (both on by default)."""
    states = each or (1, 1)
    said = ",".join(f"DISPLAY{n}={power}" for n, power in enumerate(states, 1))
    answered = [power for power in states if power >= 0] or [-1]
    power = next((p for p in answered if p != 1), answered[0])  # the helper's Combine
    return (
        f"power={power} timeout={timeout} idle={idle} media={media}"
        f" desk={len(states)} early=1 has_early=1 each={said}"
    )


HELD = live(0)

# 2026-12-14 from the real log, trimmed: the last time it was seen. That helper read no monitor.
SEEN = """\
2026-12-14 14:59:42.227 INFO  helper[30032] helper started: C:\\TvShell\\TvShell.exe
2026-12-14 15:00:12.468 INFO  desk-blank[36696] desk idle and the displays held on -> desk monitor to standby
2026-12-14 15:14:56.438 INFO  helper[30032] desk idle, ahead of Windows' timeout -> second desk monitor to standby
2026-12-14 15:15:56.512 INFO  helper[30032] desk idle and the displays held on -> desk monitor to standby
2026-12-14 15:22:52.642 INFO  helper[30032] input at the desk -> desk monitor back on
"""


def standby(each: str) -> str:
    return line(check.ALL_STANDBY) + line(check.AFTER_STANDBY + each)


def wake(each: str) -> str:
    return line("input or media at the desk -> desk monitor back on") + line(
        check.AFTER_WAKE + each
    )


WHOLE = standby("DISPLAY1=4,DISPLAY5=4") + wake("DISPLAY1=1,DISPLAY5=1")


NOW = datetime(2026, 12, 14, 18, 0, 0)  # two hours after `line`'s


def watched(*looks: tuple[str, int]) -> str:
    """tv-watch.log, by the time of each look and whether the title was playing."""
    return "".join(f"2026-12-14 {at} service=tubi playing={on} title=1\n" for at, on in looks)


PLAYING = watched(("15:59:29", 1), ("16:00:30", 1))


def measured(
    log: str,
    read: str = HELD,
    since: datetime = EPOCH,
    now: datetime = NOW,
    watch: str = PLAYING,
) -> dict[str, int]:
    return check.measure(read, log.splitlines(), since, now, watch.splitlines())


@pytest.mark.parametrize(
    "watch",
    [
        "",  # only Steam on the TV, a game being launched: 2026-12-25 16:06:47
        watched(("15:59:29", 0), ("16:00:30", 0)),  # paused
        watched(("15:59:29", 1)),  # closed before the next look
        watched(("16:00:30", 1)),
        watched(("15:58:20", 1), ("16:00:30", 1)),  # a look missing: opened again meanwhile
        watched(("15:59:00", 1), ("15:59:50", 0), ("16:00:30", 1)),  # the nearest look decides
        watched(("15:59:29", 1), ("16:00:30", 0), ("16:01:20", 1)),
    ],
)
def test_a_standby_with_nothing_playing_on_the_tv_is_not_the_case(watch):
    found = measured(WHOLE, watch=watch)
    assert found["tv_only_standbys"] == 0
    assert found["desk_standbys_nothing_seen_playing"] == 1


def test_the_watch_line_is_the_helpers_own():
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    assert '"service=" + service + " playing=" + (playing ? 1 : 0) + " title="' in source
    assert '"tv-watch.log"' in source


@pytest.mark.parametrize(("minute", "fault"), [(14, 0), (15, 1)])
def test_a_desk_windows_lit_only_just_now_is_not_late(minute, fault):
    """The PC woke with nobody there: the helper waits a whole timeout from that moment."""
    log = line(check.SCREENS_OFF) + line(check.SCREENS_ON)
    now = datetime(2026, 12, 14, 16, minute, 0)
    assert measured(log, live(5000), now=now)["desk_lit_under_tv_only"] == fault


def counts(log: str) -> dict[str, int]:
    """The readings that are not 0."""
    return {name: value for name, value in measured(log).items() if value}


def test_a_standby_and_wake_every_monitor_confirmed_counts_once_and_a_tests_own_never():
    assert counts(WHOLE) == {"tv_only_standbys": 1}
    assert counts(WHOLE.replace("helper[", "desk-blank[")) == {}


def test_only_the_helpers_since_the_given_time_count():
    assert measured(WHOLE, since=datetime(2026, 12, 15))["tv_only_standbys"] == 0


def test_the_helpers_word_alone_is_no_proof():
    assert counts(SEEN) == {}


@pytest.mark.parametrize(
    ("log", "expected"),
    [
        # one Dell of the two stayed lit, though the helper logged the standby
        (
            standby("DISPLAY1=4,DISPLAY5=1") + wake("DISPLAY1=1,DISPLAY5=1"),
            {"desk_left_lit_by_standby": 1},
        ),
        # one did not wake: it reads as in standby, or says nothing
        (
            standby("DISPLAY1=4,DISPLAY5=4") + wake("DISPLAY1=1,DISPLAY5=4"),
            {"desk_left_dark_by_wake": 1},
        ),
        (
            standby("DISPLAY1=4,DISPLAY5=4") + wake("DISPLAY1=1,DISPLAY5=-1"),
            {"desk_left_dark_by_wake": 1},
        ),
        # one silent in standby: neither seen dark nor seen lit
        (
            standby("DISPLAY1=4,DISPLAY5=-1") + wake("DISPLAY1=1,DISPLAY5=1"),
            {"desk_standby_unread": 1},
        ),
        (standby("-") + wake("DISPLAY1=1,DISPLAY5=1"), {"desk_standby_unread": 1}),
        # Windows had one of the two Dells alone, before or after
        (standby("DISPLAY1=4") + wake("DISPLAY1=1"), {}),
        (standby("DISPLAY1=4,DISPLAY5=4") + wake("DISPLAY1=1"), {}),
        # somebody was back before the standby was read, and the one before it has no wake line
        (
            standby("DISPLAY1=4,DISPLAY5=4")
            + line(check.ALL_STANDBY)
            + wake("DISPLAY1=1,DISPLAY5=1"),
            {},
        ),
        # still asleep: nobody has seen it come back
        (standby("DISPLAY1=4,DISPLAY5=4"), {}),
        # the helper was replaced meanwhile, so the later wake is of something else
        (
            standby("DISPLAY1=4,DISPLAY5=4")
            + line("helper started: x")
            + wake("DISPLAY1=1,DISPLAY5=1"),
            {},
        ),
    ],
)
def test_what_each_monitor_read_decides(log, expected):
    assert counts(log) == expected


def test_a_warn_line_is_read_too():
    bad = line(check.AFTER_WAKE + "DISPLAY1=1,DISPLAY5=4", level="WARN ")
    assert counts(bad) == {"desk_left_dark_by_wake": 1}


def test_monitors_that_refuse_are_a_fault():
    assert measured(line(check.REFUSED))["desk_standby_refused"] == 1


@pytest.mark.parametrize("each", [(1, 1), (4, 1), (1, 4), (-1, 1)])
def test_any_monitor_lit_long_after_the_timeout_is_a_fault(each):
    assert measured("", live(900, *each))["desk_lit_under_tv_only"] == 1


@pytest.mark.parametrize(
    ("log", "read"),
    [
        ("", live(899)),  # media may have stopped only just now
        ("", live(900, media="chrome")),
        ("", live(900, 4, 4)),
        ("", live(900, -1, -1)),  # no answer says nothing
        ("", live(9000, timeout=0)),  # the plan never switches the displays off
        (line(check.SCREENS_OFF), live(900)),
        (line(check.HOLDING), live(900)),  # a muted video, which `media=` does not name
        (
            line("game.cfg: game process thegame")
            + line('focus -> thegame[77] "The Game" on desk'),
            live(900),
        ),
    ],
)
def test_a_desk_lit_for_a_reason_is_no_fault(log, read):
    assert measured(log, read)["desk_lit_under_tv_only"] == 0


@pytest.mark.parametrize(
    "then",
    [
        line(check.HOLDING) + line(check.RELEASED),
        line(check.SCREENS_OFF) + line(check.SCREENS_ON),
        line("game.cfg: game process thegame")
        + line("focus -> thegame[77] on desk")
        + line("focus -> thegame[77] on tv"),
    ],
)
def test_a_reason_that_ended_excuses_nothing(then):
    assert measured(then, live(900))["desk_lit_under_tv_only"] == 1


@pytest.mark.parametrize(
    ("read", "fault"),
    [
        (live(20, 4, 4), 1),
        (live(540, 4, 4), 1),
        (live(20, 1, 4), 1),  # one of the two
        (live(20, 1, -1), 1),  # silent under somebody, as a Dell the wake never reached
        (live(19, 4, 4), 0),  # the wake may still be on its way
        (live(700, 4, 4), 0),  # nobody is back
        (live(20), 0),
    ],
)
def test_any_monitor_dark_under_somebody_is_a_fault(read, fault):
    assert measured("", read)["desk_dark_with_someone_back"] == fault


@pytest.mark.parametrize(
    "read", ["", "power=1 timeout=600 idle=0 media=- desk=2 early=1 has_early=1"]
)
def test_a_helper_that_answers_otherwise_is_not_read_as_a_pass(read):
    with pytest.raises(ValueError, match="desk-blank read"):
        measured(WHOLE, read)


def test_the_messages_are_the_helpers_own():
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    whole = (check.ALL_STANDBY, check.REFUSED, check.HOLDING, check.RELEASED)
    for message in (*whole, check.SCREENS_ON.removesuffix("on"), check.STARTED):
        assert message in source, message
    assert '"desk monitors after the " + (wake ? "wake" : "standby") + ": "' in source
    assert '"off or dimmed"' in source
    assert '"game process "' in source


@pytest.mark.parametrize(
    ("replies", "asked"),
    [
        ([live(20)], 1),
        ([live(20, 1, -1), live(25)], 2),  # it missed one question
        ([live(20, 1, -1)] * 3, 3),  # silent to the end
        ([""], 1),
    ],
)
def test_a_silent_monitor_is_asked_again(monkeypatch, replies, asked):
    left = list(replies)
    monkeypatch.setattr(check, "ask", lambda exe: left.pop(0))
    monkeypatch.setattr(check.time, "sleep", lambda seconds: None)
    assert check.ask_until_answered(Path("x")) == replies[asked - 1]
    assert not left


def test_report_reads_both_logs_and_survives_their_absence(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(check, "ask", lambda exe: HELD)
    args = ["report", str(tmp_path / "TvShell.exe"), str(tmp_path)]
    assert check.main(args) == 0
    assert "tv_only_standbys = 0" in capsys.readouterr().out
    (tmp_path / "tvshell.old.log").write_text(WHOLE, encoding="utf-8")
    (tmp_path / "tvshell.log").write_text(line(check.REFUSED), encoding="utf-8")
    (tmp_path / "tv-watch.log").write_text(PLAYING, encoding="utf-8")
    assert check.main([*args, "--since", "2026-12-14T11:00:00"]) == 0
    out = capsys.readouterr().out
    assert "tv_only_standbys = 1" in out
    assert "desk_standby_refused = 1" in out


def test_the_check_waits_for_the_case_and_bounds_every_reading():
    spec_toml = tomllib.loads((REPO / "checks" / "desk-tv-only.toml").read_text(encoding="utf-8"))
    assert spec_toml["case"] == "tv_only_standbys"
    bounds = spec_toml["measure"]
    unbounded = {"desk_standby_unread", "desk_standbys_nothing_seen_playing"}
    assert set(bounds) == set(measured(WHOLE)) - unbounded
    assert bounds.pop("tv_only_standbys") == {"min": 1}
    assert all(bound == {"max": 0} for bound in bounds.values())
