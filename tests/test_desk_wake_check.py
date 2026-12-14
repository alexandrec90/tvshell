"""`checks/desk_wake.py`: the measurement behind the `dell-wake` acceptance check.

It must count a DDC "off" from monitor-idle-off.ps1 inside a period Windows had the screens
off, and a TV resolution fix that re-applied the whole layout, and nothing else.
"""

import importlib.util
import os
import re
import sys
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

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
    return desk_wake.measure(helper.splitlines(), idle.splitlines(), since, NOW)


def test_the_night_the_dell_woke_half_width_counts_both_causes():
    assert measured(HELPER_NIGHT, IDLE_NIGHT) == {
        "ddc_off_while_screens_off": 1,
        "whole_layout_tv_fixes": 1,
        "screens_off_periods": 1,
        "tv_fixes": 1,
        "owner_marked_wrong_wakes": 0,
    }


def test_the_fixed_night_counts_neither():
    assert measured(HELPER_FIXED, IDLE_FIXED) == {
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


def test_since_is_the_latest_of_a_day_ago_and_each_file(tmp_path):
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
        "ddc_off_while_screens_off = 1",
        "whole_layout_tv_fixes = 2",
        "screens_off_periods = 1",
        "tv_fixes = 2",
        "owner_marked_wrong_wakes = 0",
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
    assert check["measure"]["ddc_off_while_screens_off"] == {"max": 0}
    assert check["measure"]["whole_layout_tv_fixes"] == {"max": 0}
    assert "desk_wake.py" in check["run"][0]
