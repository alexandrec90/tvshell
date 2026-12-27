"""`checks/desk_wake.py`: the measurement behind the `dell-wake` acceptance check.

It must count a DDC "off" from monitor-idle-off.ps1 inside a period Windows had the screens
off, and a TV resolution fix that re-applied the whole layout, and nothing else. And it must
wait for a night the owner came back from without marking the Dell's picture as wrong: it had
passed with no such night and with such a mark (the checker, 2026-12-27).
"""

import importlib.util
import os
import re
import sys
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "checks" / "desk_wake.py"
spec = importlib.util.spec_from_file_location("desk_wake_check", SCRIPT)
assert spec is not None and spec.loader is not None, f"cannot load {SCRIPT}"
desk_wake = importlib.util.module_from_spec(spec)
sys.modules["desk_wake_check"] = desk_wake
spec.loader.exec_module(desk_wake)

EPOCH = datetime(2026, 12, 14, 0, 0, 0)
NOW = datetime(2026, 12, 14, 12, 0, 0)

# 2026-12-14 from the real logs, trimmed: the night the Dell woke half-width.
HELPER_NIGHT = """\
2026-12-14 02:23:27.874 INFO  helper[26056] desk idle and the displays held on -> desk monitor to standby
2026-12-14 02:26:27.026 INFO  helper[26056] input at the desk -> desk monitor back on
2026-12-14 02:37:47.049 INFO  helper[26056] Windows turned the displays off or dimmed
2026-12-14 06:30:48.305 INFO  desk-primary[6620] tv.cfg: TV monitor RGT1352,MEIA005, mode 1280x768
2026-12-14 06:30:49.108 WARN  helper[26056] the TV is at 1024x768, tv.cfg wants 1280x768 -> setting it, at -3200,0
2026-12-14 06:30:49.272 INFO  helper[26056] the TV is at 1280x768, at -3200,0 (SetDisplayConfig, the whole layout)
2026-12-14 11:11:32.944 INFO  helper[26056] Windows turned the displays on
"""
IDLE_NIGHT = """\
2026-12-14 02:23:00 idle 603.422s -> off: \\\\.\\DISPLAY5
2026-12-14 02:26:25 input -> on: \\\\.\\DISPLAY5
2026-12-14 02:38:06 idle 604.734s -> off: \\\\.\\DISPLAY5
2026-12-14 11:11:35 input -> on: \\\\.\\DISPLAY5
"""

# The same night with both fixes: the idle script's off 30 s before Windows', and the TV alone.
HELPER_FIXED = HELPER_NIGHT.replace(
    "SetDisplayConfig, the whole layout", "ChangeDisplaySettingsEx, the TV alone"
)
IDLE_FIXED = IDLE_NIGHT.replace("02:38:06 idle 604.734s", "02:37:17 idle 570.201s")


def measured(helper: str, idle: str, since: datetime = EPOCH) -> dict[str, int]:
    return desk_wake.measure(helper.splitlines(), idle.splitlines(), since, NOW, EPOCH)


def test_the_night_the_dell_woke_half_width_counts_both_causes():
    assert measured(HELPER_NIGHT, IDLE_NIGHT) == {
        "nights_woken_whole": 0,
        "ddc_off_while_screens_off": 1,
        "whole_layout_tv_fixes": 1,
        "screens_off_periods": 1,
        "tv_fixes": 1,
        "owner_marked_wrong_wakes": 0,
    }


def test_the_fixed_night_counts_neither():
    assert measured(HELPER_FIXED, IDLE_FIXED) == {
        "nights_woken_whole": 0,
        "ddc_off_while_screens_off": 0,
        "whole_layout_tv_fixes": 0,
        "screens_off_periods": 1,
        "tv_fixes": 1,
        "owner_marked_wrong_wakes": 0,
    }


def test_the_helpers_own_standby_after_windows_cut_the_signal_counts():
    # DeskBlank took over the idle script's job: its standby lines count as the script's did.
    helper = (
        "2026-12-14 10:00:00.000 INFO  helper[1] Windows turned the displays off or dimmed\n"
        "2026-12-14 10:00:19.000 INFO  helper[1] desk idle, ahead of Windows' timeout -> second desk monitor to standby\n"
        "2026-12-14 10:30:00.000 INFO  helper[1] Windows turned the displays on\n"
        "2026-12-14 11:00:00.000 INFO  helper[1] desk idle, ahead of Windows' timeout -> second desk monitor to standby\n"
    )
    assert measured(helper, "")["ddc_off_while_screens_off"] == 1


def test_an_off_with_no_monitor_switched_does_not_count():
    idle = "2026-12-14 03:00:00 idle 603.359s -> off: \n"
    assert measured(HELPER_NIGHT, idle)["ddc_off_while_screens_off"] == 0


def test_screens_still_off_at_the_end_run_to_now():
    helper = "2026-12-14 10:00:00.000 INFO  helper[1] Windows turned the displays off or dimmed\n"
    idle = "2026-12-14 10:30:00 idle 600.000s -> off: \\\\.\\DISPLAY5\n"
    found = measured(helper, idle)
    assert found["screens_off_periods"] == 1
    assert found["ddc_off_while_screens_off"] == 1


def test_another_roles_lines_do_not_count():
    helper = (
        "2026-12-14 10:00:00.000 INFO  tv-mode[1] Windows turned the displays off or dimmed\n"
        "2026-12-14 10:00:01.000 INFO  tv-mode[1] the TV is at 1280x768, at -3200,0 (SetDisplayConfig, the whole layout)\n"
    )
    idle = "2026-12-14 10:30:00 idle 600.000s -> off: \\\\.\\DISPLAY5\n"
    assert measured(helper, idle) == {
        "nights_woken_whole": 0,
        "ddc_off_while_screens_off": 0,
        "whole_layout_tv_fixes": 0,
        "screens_off_periods": 0,
        "tv_fixes": 0,
        "owner_marked_wrong_wakes": 0,
    }


def test_lines_before_since_do_not_count():
    found = measured(HELPER_NIGHT, IDLE_NIGHT, since=datetime(2026, 12, 14, 11, 0))
    assert found["ddc_off_while_screens_off"] == 0
    assert found["whole_layout_tv_fixes"] == 0


def test_an_off_in_a_night_the_install_cut_in_two_still_counts():
    # the helper was installed at 02:00, with the screens off since before
    helper = (
        "2026-12-14 01:00:00.000 INFO  helper[1] Windows turned the displays off or dimmed\n"
        "2026-12-14 02:00:00.000 INFO  helper[2] helper started: x\n"
        "2026-12-14 02:00:00.012 INFO  helper[2] Windows turned the displays off or dimmed\n"
        "2026-12-14 03:00:00.000 INFO  helper[2] desk idle, ahead of Windows' timeout -> second desk monitor to standby\n"
        "2026-12-14 09:00:00.000 INFO  helper[2] Windows turned the displays on\n"
    )
    found = measured(helper, "", since=datetime(2026, 12, 14, 2, 30))
    assert found["ddc_off_while_screens_off"] == 1
    assert found["screens_off_periods"] == 1


def test_a_helper_started_with_the_screens_on_ends_the_period_before_it():
    helper = (
        "2026-12-14 01:00:00.000 INFO  helper[1] Windows turned the displays off or dimmed\n"
        "2026-12-14 02:00:00.000 INFO  helper[2] helper started: x\n"
        "2026-12-14 03:00:00.000 INFO  helper[2] desk idle, ahead of Windows' timeout -> second desk monitor to standby\n"
    )
    found = measured(helper, "")
    assert found["ddc_off_while_screens_off"] == 0
    assert found["screens_off_periods"] == 1


def night(*lines: tuple[str, str]) -> str:
    return "".join(f"2026-12-14 {at}.000 INFO  helper[1] {message}\n" for at, message in lines)


OFF, LIT, BACK_ON = desk_wake.SCREENS_OFF, desk_wake.SCREENS_ON, desk_wake.WOKEN
BY_HAND = "focus -> explorer[11776] on desk"
# 2026-12-19 from the real log, on this file's date: at 06:11 and at 11:04 one input lit the
# screens and nobody stayed; from 11:24 somebody used the desk.
ASLEEP = (("00:48:43", OFF), ("06:11:54", LIT), ("06:11:58", BACK_ON), ("06:21:52", OFF))
RETURN = (("11:24:11", LIT), ("11:24:15", BACK_ON), ("11:24:19", BY_HAND), ("11:37:17", OFF))


def nights(*lines: tuple[str, str]) -> int:
    return measured(night(*lines), "")["nights_woken_whole"]


def test_a_night_counts_once_somebody_has_used_the_desk():
    assert nights(*ASLEEP) == 0
    assert nights(*ASLEEP, *RETURN) == 1
    assert nights(*ASLEEP, *RETURN, ("11:39:24", LIT), ("11:39:27", BACK_ON)) == 1  # once
    assert nights(*ASLEEP, *RETURN[:-1]) == 1  # still at it


@pytest.mark.parametrize(
    "lines",
    [
        (("08:48:43", OFF), *RETURN),  # not a night
        (*ASLEEP, *RETURN[:2], RETURN[3]),  # no window focused
        (*ASLEEP, *RETURN[:2], ("11:24:19", "focus -> pythonw[1] on desk"), RETURN[3]),
        (*ASLEEP, *RETURN[:2], ("11:24:19", 'focus -> chrome[1] "x" on tv'), RETURN[3]),
        (*ASLEEP, RETURN[0], *RETURN[2:]),  # the second Dell never answered its wake
        (*ASLEEP, *RETURN[:3], ("11:34:17", OFF)),  # Windows' own timeout: one input
        (*ASLEEP, *RETURN[:3], ("11:30:00", "power: Suspend"), RETURN[3]),
        # the PC slept, as it did not the night of the fault
        (("00:48:43", OFF), ("00:48:50", "power: Suspend"), *RETURN),
        # nobody saw the screens come on: the PC was off meanwhile
        (("00:48:43", OFF), ("11:20:00", "helper started: x"), *RETURN[1:]),
    ],
)
def test_what_is_no_night_the_owner_saw_the_end_of(lines):
    assert nights(*lines) == 0


def test_a_helper_replaced_in_the_night_does_not_end_it():
    replaced = (("03:00:00", "helper started: x"), ("03:00:00", OFF))
    assert nights(ASLEEP[0], *replaced, *RETURN) == 1


def test_a_night_the_owner_marked_is_not_a_whole_one():
    marked = night(*ASLEEP, *RETURN) + WOKE_WRONG_LINE.replace("11:12:00", "11:30:00")
    found = measured(marked, "")
    assert found["nights_woken_whole"] == 0
    assert found["owner_marked_wrong_wakes"] == 1


def test_nights_count_from_their_own_start():
    lines = night(*ASLEEP, *RETURN).splitlines()
    late = datetime(2026, 12, 14, 11, 50)
    assert desk_wake.measure(lines, [], late, NOW, EPOCH)["nights_woken_whole"] == 1
    assert desk_wake.measure(lines, [], EPOCH, NOW, late)["nights_woken_whole"] == 0


def test_since_is_the_newest_file_and_a_day_ago_without_one(tmp_path):
    assert desk_wake.since_of([], NOW) == NOW - timedelta(hours=24)
    assert desk_wake.since_of([tmp_path / "missing.exe"], NOW) == NOW - timedelta(hours=24)
    older, newer = tmp_path / "TvShell.exe", tmp_path / "monitor-idle-off.ps1"
    for path, when in (
        (older, datetime(2026, 12, 14, 9, 0)),
        (newer, datetime(2026, 12, 14, 10, 0)),
    ):
        path.write_bytes(b"")
        os.utime(path, (when.timestamp(), when.timestamp()))
    assert desk_wake.since_of([older, newer], NOW) == datetime(2026, 12, 14, 10, 0)
    # a fault of the installed code stays one after a day
    week_on = NOW + timedelta(days=7)
    assert desk_wake.since_of([older, newer], week_on) == datetime(2026, 12, 14, 10, 0)


def test_report_reads_both_helper_logs_and_the_idle_log(tmp_path, capsys):
    (tmp_path / "tvshell.old.log").write_text(HELPER_NIGHT, encoding="utf-8")
    (tmp_path / "tvshell.log").write_text(
        "2026-12-14 11:30:00.000 INFO  helper[2] the TV is at 1280x768, at -3200,0 (SetDisplayConfig, the whole layout)\n",
        encoding="utf-8",
    )
    idle = tmp_path / "monitor-idle-off.log"
    idle.write_text(IDLE_NIGHT, encoding="utf-8")
    assert desk_wake.report(tmp_path, idle, [], NOW) == 0
    assert capsys.readouterr().out.splitlines() == [
        "owner_marked_wrong_wakes = 0",
        "nights_woken_whole = 0",
        "ddc_off_while_screens_off = 1",
        "whole_layout_tv_fixes = 2",
        "screens_off_periods = 1",
        "tv_fixes = 2",
    ]


# The ERROR the helper logs when the owner picks the tray's desk item, as Mark.Now's caller
# writes it: the Dell's picture is on the glass, and this is the only record of it.
WOKE_WRONG_LINE = (
    "2026-12-14 11:12:00.000 ERROR helper[26056] problem marked on the TV (the tray menu: a desk"
    " monitor woke with a wrong picture): the screenshots and the last of the trace and logs"
    " are in C:\\Users\\x\\AppData\\Local\\TvShell\\marks\\20261214-111200\n"
)


def test_the_owners_mark_of_a_wrong_wake_counts():
    found = measured(HELPER_FIXED + WOKE_WRONG_LINE, IDLE_FIXED)
    assert found["owner_marked_wrong_wakes"] == 1
    assert found["ddc_off_while_screens_off"] == 0


def test_another_mark_is_not_a_wrong_wake():
    other = WOKE_WRONG_LINE.replace(
        "the tray menu: a desk monitor woke with a wrong picture", "the tray menu"
    )
    assert measured(other, "")["owner_marked_wrong_wakes"] == 0


def test_the_helpers_tray_item_logs_what_the_check_counts():
    """The text lives in two languages; a rename on one side would silently read zero."""
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    const = re.search(r'const string DeskWokeWrong = "([^"]+)";', source)
    assert const is not None, "Mark.DeskWokeWrong is gone from helper/TvShell.cs"
    assert "markWanted = Mark.DeskWokeWrong" in source
    assert 'Cfg.Error("problem marked on the TV (" + why + ")' in source
    assert desk_wake.WOKE_WRONG == f"problem marked on the TV ({const.group(1)})"


def test_missing_logs_read_as_empty(tmp_path, capsys):
    assert desk_wake.report(tmp_path, tmp_path / "none.log", [], NOW) == 0
    assert "ddc_off_while_screens_off = 0" in capsys.readouterr().out


def test_the_check_bounds_what_the_script_prints():
    check = tomllib.loads((REPO / "checks" / "dell-wake.toml").read_text(encoding="utf-8"))
    assert check["case"] == "nights_woken_whole"
    assert check["measure"] == {
        "owner_marked_wrong_wakes": {"max": 0},
        "nights_woken_whole": {"min": 1},
        "ddc_off_while_screens_off": {"max": 0},
        "whole_layout_tv_fixes": {"max": 0},
    }
    assert "desk_wake.py" in check["run"][0]


def test_the_messages_are_the_helpers_own():
    source = (REPO / "helper" / "TvShell.cs").read_text(encoding="utf-8")
    assert f'Cfg.Log("{desk_wake.WOKEN}"' in source
    assert f'Cfg.Log("{desk_wake.STARTED}"' in source
    assert 'Cfg.Log("power: " + e.Mode)' in source
