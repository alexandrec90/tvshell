"""The TV's resolution, kept at what ``tv.cfg`` wants (``TvMode`` in helper/TvShell.cs).

On 2026-12-10 a second desk monitor made a new set of monitors, Windows started that set's
layout with the plasma at 1024x768, and the plasma showed it with the right side off the
screen. Every layout before had it at 1280x768. Nothing the helper checked was wrong: every
window fitted the 1024x768 it was given. ``mode=1280x768`` in ``tv.cfg`` now names the mode,
and the helper puts the TV back in it.

The decisions run through the exe's ``tv-mode`` mode (``ci_e2e``, ``tests/conftest.py``).
The last two tests are the real thing, through the installed helper, and are ``local``:
the read-only check, and the drill, which puts this PC's TV in 1024x768 for real and needs
the running helper to put it back.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tvshell import processes
from tvshell.tiles import INSTALL_DIR

BAD = 254
# `tv-mode check` and `tv-mode drill` exit codes (TvMode.Cli).
RIGHT, WRONG, NO_TV = 0, 3, 4
DRILL_PASSED, DRILL_NOT_AT_WANTED, DRILL_NOTHING, DRILL_NO_HELPER = 0, 3, 4, 6

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
# The `local` tests below reach the ones that read and change this PC's real TV.
COVERS = (
    "TvMode.Parse",
    "TvMode.Text",
    "TvMode.Plan",
    "TvMode.Place",
    "TvMode.DrillSize",
    "TvMode.TvAloneFirst",
    "TvMode.Cli",
    "mode:tv-mode",
    "TvDisplay.Load",
    "TvDisplay.Find",
    "TvMode.Drill",
    "TvMode.Listed",
    "TvMode.Apply",
    "TvMode.SizeNow",
    "TvMode.ViaDisplayConfig",
    "TvMode.ViaDisplaySettings",
    "TvMode.Ensure",
    "TrayHelper.Running",
)


def tv_mode(exe: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - our own build
        [str(exe), "tv-mode", *args], check=False, capture_output=True, text=True, timeout=60
    )


@pytest.mark.ci_e2e
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1280x768", "1280x768"),
        (" 1280 X 768 ", "1280x768"),
        ("1920x1080", "1920x1080"),
        ("1280", "-"),
        ("1280x", "-"),
        ("x768", "-"),
        ("0x768", "-"),
        ("-1280x768", "-"),
        ("1280x768x60", "-"),
        ("wide", "-"),
        ("99999x768", "-"),
    ],
)
def test_parse(exe, text, expected):
    done = tv_mode(exe, "parse", text)
    assert done.returncode == 0
    assert done.stdout.strip() == expected


@pytest.mark.ci_e2e
@pytest.mark.parametrize(
    ("wanted", "current", "expected"),
    [
        # regression: the new layout's 1024x768, with tv.cfg wanting 1280x768
        ("1280x768", "1024x768", 1),
        ("1280x768", "1280x768", 0),
        ("1280x768", "1280x720", 1),  # same width, other height
        # no mode wanted: the helper never changes the TV's resolution
        ("-", "1024x768", 0),
    ],
)
def test_plan(exe, wanted, current, expected):
    assert tv_mode(exe, "plan", wanted, current).returncode == expected


@pytest.mark.ci_e2e
@pytest.mark.parametrize(
    "args", [["plan"], ["plan", "1280x768"], ["plan", "wide", "1024x768"], ["plan", "-", "wide"]]
)
def test_plan_with_bad_arguments_is_an_error(exe, args):
    assert tv_mode(exe, *args).returncode == BAD


@pytest.mark.ci_e2e
@pytest.mark.parametrize(
    ("wanted", "tv", "others", "expected"),
    [
        # regression: this PC since 2026-12-10, the TV left of two desk monitors; it keeps its
        # right edge against the desk, so widening it overlaps nothing
        ("1280x768", "-2944,0,1024,768", ["-1920,0,1920,1200", "0,0,1920,1200"], "-3200,0"),
        # back the other way, 1280 wide to 1024: narrowing it leaves no gap
        ("1024x768", "-3200,0,1280,768", ["-1920,0,1920,1200", "0,0,1920,1200"], "-2944,0"),
        # the TV right of the desk keeps its left edge
        ("1280x768", "1920,0,1024,768", ["0,0,1920,1200"], "1920,0"),
        # touching at the edge but not side by side (the other one is below): top-left kept
        ("1280x768", "-2944,0,1024,768", ["-1920,800,1920,1200"], "-2944,0"),
        # alone
        ("1280x768", "0,0,1024,768", [], "0,0"),
    ],
)
def test_place(exe, wanted, tv, others, expected):
    done = tv_mode(exe, "place", wanted, tv, *others)
    assert done.returncode == 0
    assert done.stdout.strip() == expected


@pytest.mark.ci_e2e
@pytest.mark.parametrize(
    "args",
    [
        ["place", "1280x768"],
        ["place", "wide", "0,0,1,1"],
        ["place", "1280x768", "0,0,1"],
        ["place", "1280x768", "a,0,1,1"],
    ],
)
def test_place_with_bad_arguments_is_an_error(exe, args):
    assert tv_mode(exe, *args).returncode == BAD


@pytest.mark.ci_e2e
@pytest.mark.parametrize(
    ("wanted", "listed", "expected"),
    [
        # the fault itself, when the TV can show it
        ("1280x768", ["1280x768", "1024x768", "800x600"], "1024x768"),
        # wanted 1024x768: some other listed size
        ("1024x768", ["1024x768", "800x600"], "800x600"),
        ("1280x768", ["1280x768", "1366x768"], "1366x768"),
        # nothing else listed
        ("1280x768", ["1280x768"], "-"),
        ("1280x768", [], "-"),
    ],
)
def test_drill_size(exe, wanted, listed, expected):
    done = tv_mode(exe, "drill-size", wanted, *listed)
    assert done.returncode == 0
    assert done.stdout.strip() == expected


ALONE, LAYOUT = 1, 0


@pytest.mark.ci_e2e
@pytest.mark.parametrize(
    ("now", "listed", "expected"),
    [
        # regression: the drill (and a new layout) leave the TV in a mode it lists, and putting
        # it back re-applied every display's path; on 2026-12-14 the second Dell, asleep on the
        # Intel output, then woke showing the left half of its picture stretched. The TV alone.
        ("1024x768", ["1280x768", "1024x768", "800x600"], ALONE),
        ("1280x768", ["1280x768", "1024x768"], ALONE),
        # Windows' default for the plasma, not in its list: ChangeDisplaySettingsEx refuses
        # any change naming the TV then, so the whole layout goes first
        ("852x480", ["1280x768", "1024x768"], LAYOUT),
        ("1024x768", [], LAYOUT),
    ],
)
def test_alone_first(exe, now, listed, expected):
    assert tv_mode(exe, "alone-first", now, *listed).returncode == expected


@pytest.mark.ci_e2e
@pytest.mark.parametrize(
    "args", [["alone-first"], ["alone-first", "wide"], ["alone-first", "1024x768", "wide"]]
)
def test_alone_first_with_bad_arguments_is_an_error(exe, args):
    assert tv_mode(exe, *args).returncode == BAD


@pytest.mark.ci_e2e
def test_unknown_or_missing_subcommand_is_an_error(exe):
    assert tv_mode(exe).returncode == BAD
    assert tv_mode(exe, "set").returncode == BAD


def beside(exe: Path, folder: Path, cfg: str | None) -> Path:
    """A copy of the helper in `folder`, with `cfg` as the tv.cfg beside it (None: no tv.cfg)."""
    folder.mkdir()
    copy = folder / "TvShell.exe"
    shutil.copy2(exe, copy)
    if cfg is not None:
        (folder / "tv.cfg").write_text(cfg, encoding="utf-8")
    return copy


@pytest.mark.ci_e2e
def test_check_reads_the_wanted_mode_from_tv_cfg(exe, tmp_path):
    # The TV is named by a code no display has, so whatever the machine, there is no TV:
    # a mode wanted with no TV found is 4, and the check printed what tv.cfg wants.
    copy = beside(exe, tmp_path / "wants", "monitor=NOSUCH9\n# the plasma\nmode = 1280x768\n")
    done = tv_mode(copy, "check")
    assert done.returncode == NO_TV, done.stdout
    assert done.stdout.strip() == "tv - wanted 1280x768"


@pytest.mark.ci_e2e
# Not `mode=wide`: that is an ERROR in the real log (tv.cfg is wrong), and the deploy runs
# these tests on the TV's PC, where the health check would take it for the TV's own.
@pytest.mark.parametrize("cfg", [None, "monitor=NOSUCH9\n"])
def test_check_without_a_wanted_mode_passes(exe, tmp_path, cfg):
    # No tv.cfg, or no mode= line: nothing is wanted, and nothing is changed.
    copy = beside(exe, tmp_path / "none", cfg)
    done = tv_mode(copy, "check")
    assert done.returncode == RIGHT, done.stdout
    assert done.stdout.strip().endswith("wanted -")


@pytest.mark.ci_e2e
def test_drill_without_a_wanted_mode_changes_nothing(exe, tmp_path, held_mutex):
    copy = beside(exe, tmp_path / "nodrill", "monitor=NOSUCH9\n")
    assert tv_mode(copy, "drill", held_mutex).returncode == DRILL_NOTHING


@pytest.mark.ci_e2e
def test_drill_without_a_running_helper_changes_nothing(exe, tmp_path):
    # regression: on 2026-12-26, the helper switched off by the owner, the drill below set the
    # TV to 1024x768 for a helper that was not there, and logged an ERROR 15 seconds later.
    copy = beside(exe, tmp_path / "nohelper", "monitor=NOSUCH9\nmode=1280x768\n")
    done = tv_mode(copy, "drill", r"Local\TvShellTestNoSuchHelper")
    assert done.returncode == DRILL_NO_HELPER, done.stdout
    assert "no tray helper is running" in done.stdout


def installed() -> Path:
    path = INSTALL_DIR / "TvShell.exe"
    if not path.exists():
        pytest.fail(f"no installed helper at {path}: run python -m tvshell.deploy")
    if not (INSTALL_DIR / "tv.cfg").exists():
        pytest.fail(f"no tv.cfg in {INSTALL_DIR}: the TV is not named, so its mode cannot be kept")
    return path


@pytest.mark.local
def test_this_pcs_tv_is_at_the_mode_tv_cfg_wants():
    """This PC's real TV, read (never changed) by the installed helper."""
    done = tv_mode(installed(), "check")
    assert "wanted -" not in done.stdout, f"tv.cfg in {INSTALL_DIR} names no mode=: {done.stdout}"
    assert done.returncode == RIGHT, (
        f"the installed helper answered {done.returncode}: {done.stdout}"
    )


@pytest.mark.local
def test_the_running_helper_puts_this_pcs_tv_back_in_its_mode():
    """The fault for real: the TV is put in 1024x768, and the running helper must undo it.

    The TV flickers for a moment, as with the deploy's display drill. With no helper running
    (the owner may switch it off; one that should be running is the health check's to report)
    the drill must refuse, and leave the TV as it is.
    """
    expected = DRILL_PASSED if processes.running_helpers() else DRILL_NO_HELPER
    done = tv_mode(installed(), "drill")
    assert done.returncode == expected, f"the drill answered {done.returncode}: {done.stdout}"
    assert tv_mode(installed(), "check").returncode == RIGHT
