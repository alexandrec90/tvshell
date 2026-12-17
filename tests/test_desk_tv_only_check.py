"""`checks/desk_tv_only.py`: the measurement behind the `desk-tv-only` acceptance check.

It must count a standby of every desk monitor that was followed by its wake, see a desk left lit
under the TV or dark under somebody, and take nothing else for either.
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
HELD = "power=1 timeout=600 idle=0 media=- desk=2 early=1 has_early=1"

# 2026-12-14 from the real log, trimmed: the last time it was seen.
SEEN = """\
2026-12-14 14:59:42.227 INFO  helper[30032] helper started: C:\\TvShell\\TvShell.exe
2026-12-14 15:00:12.468 INFO  desk-blank[36696] desk idle and the displays held on -> desk monitor to standby
2026-12-14 15:14:56.438 INFO  helper[30032] desk idle, ahead of Windows' timeout -> second desk monitor to standby
2026-12-14 15:15:56.512 INFO  helper[30032] desk idle and the displays held on -> desk monitor to standby
2026-12-14 15:22:52.642 INFO  helper[30032] input at the desk -> desk monitor back on
"""


def line(message: str, at: str = "16:00:00.000") -> str:
    return f"2026-12-14 {at} INFO  helper[30032] {message}\n"


def measured(log: str, read: str = HELD, since: datetime = EPOCH) -> dict[str, int]:
    return check.measure(read, log.splitlines(), since)


def lit(idle: int, power: int = 1, media: str = "-", timeout: int = 600) -> str:
    return f"power={power} timeout={timeout} idle={idle} media={media} desk=2 early=1 has_early=1"


def test_the_standby_seen_for_real_counts_once_and_a_tests_own_never():
    assert measured(SEEN) == {
        "tv_only_standbys": 1,
        "desk_standby_refused": 0,
        "desk_lit_under_tv_only": 0,
        "desk_dark_with_someone_back": 0,
    }


def test_only_the_helpers_since_the_given_time_count():
    assert measured(SEEN, since=datetime(2026, 12, 15))["tv_only_standbys"] == 0


@pytest.mark.parametrize(
    "log",
    [
        # still asleep: nobody has seen it come back
        "".join(SEEN.splitlines(keepends=True)[:-1]),
        # the helper was replaced meanwhile, so the later wake is of something else
        "".join(SEEN.splitlines(keepends=True)[:-1])
        + line("helper started: x")
        + line("input or media at the desk -> desk monitor back on"),
        # the second Dell alone, ahead of Windows' own timeout
        line("desk idle, ahead of Windows' timeout -> second desk monitor to standby")
        + line("input or media at the desk -> desk monitor back on"),
    ],
)
def test_what_is_not_a_whole_standby_and_wake_is_not_the_case(log):
    assert measured(log)["tv_only_standbys"] == 0


def test_monitors_that_refuse_are_a_fault():
    assert measured(SEEN + line(check.REFUSED))["desk_standby_refused"] == 1


def test_a_desk_lit_long_after_the_timeout_is_a_fault():
    assert measured(SEEN, lit(900))["desk_lit_under_tv_only"] == 1


@pytest.mark.parametrize(
    ("log", "read"),
    [
        ("", lit(899)),  # media may have stopped only just now
        ("", lit(900, media="chrome")),
        ("", lit(900, power=4)),
        ("", lit(900, power=-1)),  # no answer says nothing
        ("", lit(9000, timeout=0)),  # the plan never switches the displays off
        (line(check.SCREENS_OFF), lit(900)),
        (line(check.HOLDING), lit(900)),  # a muted video, which `media=` does not name
        (
            line("game.cfg: game process thegame")
            + line('focus -> thegame[77] "The Game" on desk'),
            lit(900),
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
    assert measured(then, lit(900))["desk_lit_under_tv_only"] == 1


@pytest.mark.parametrize(
    ("read", "fault"),
    [
        (lit(20, power=4), 1),
        (lit(540, power=4), 1),
        (lit(19, power=4), 0),  # the wake may still be on its way
        (lit(700, power=4), 0),  # nobody is back
        (lit(20), 0),
        (lit(20, power=-1), 0),
    ],
)
def test_a_desk_dark_under_somebody_is_a_fault(read, fault):
    assert measured(SEEN, read)["desk_dark_with_someone_back"] == fault


def test_a_helper_that_answers_otherwise_is_not_read_as_a_pass():
    with pytest.raises(ValueError, match="desk-blank read"):
        measured(SEEN, "")


def test_the_messages_are_the_helpers_own():
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    whole = (check.ALL_STANDBY, check.REFUSED, check.BACK_ON, check.HOLDING, check.RELEASED)
    for message in (*whole, check.SCREENS_ON.removesuffix("on"), check.STARTED):
        assert message in source, message
    assert '"off or dimmed"' in source
    assert '"game process "' in source


def test_report_reads_both_logs_and_survives_their_absence(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(check, "ask", lambda exe: HELD)
    args = ["report", str(tmp_path / "TvShell.exe"), str(tmp_path)]
    assert check.main(args) == 0
    assert "tv_only_standbys = 0" in capsys.readouterr().out
    (tmp_path / "tvshell.old.log").write_text(SEEN, encoding="utf-8")
    (tmp_path / "tvshell.log").write_text(line(check.REFUSED), encoding="utf-8")
    assert check.main([*args, "--since", "2026-12-14T11:00:00"]) == 0
    out = capsys.readouterr().out
    assert "tv_only_standbys = 1" in out
    assert "desk_standby_refused = 1" in out


def test_the_check_waits_for_the_case_and_bounds_every_reading():
    spec_toml = tomllib.loads((REPO / "checks" / "desk-tv-only.toml").read_text(encoding="utf-8"))
    assert spec_toml["case"] == "tv_only_standbys"
    assert set(spec_toml["measure"]) == set(measured(SEEN))
    assert spec_toml["measure"]["tv_only_standbys"] == {"min": 1}
