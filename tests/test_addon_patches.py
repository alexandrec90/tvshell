"""The helper's patches to third-party Kodi add-ons (``EnsureAddonPatches`` in helper/TvShell.cs).

An add-on update overwrites them, so the helper re-applies them on every start. The
``patch-addons <dir>`` mode applies them to a fake add-ons directory here.

The SlyGuy stream patch is the one with behaviour: with no HLS stream under
``max_bandwidth``, SlyGuy removed none and the player chose from all of them, so a cap of
0.5 below Pluto's lowest stream (0.7) lifted the cap instead of lowering it
(2026-12-11). The fake proxy.py carries SlyGuy's own lines, so the test runs the patched
code.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci_e2e

# What this module exercises in the helper (tests/test_helper_coverage.py holds it to that).
COVERS = (
    "Helper.EnsureAddonPatches",
    "Helper.PatchAddon",
    "Helper.PatchAddonsCli",
    "mode:patch-addons",
)

GUI = Path("script.module.slyguy/resources/modules/slyguy/gui.py")
PROXY = Path("script.module.slyguy/resources/lib/proxy.py")
CBC = Path("plugin.audio.cbcradio/now_playing.py")

GUI_TEXT = "x = {\n    'max_bandwidth': settings.getInt('max_bandwidth', 0),\n}\n"
CBC_TEXT = "response = urllib.request.urlopen(url)\n"

# SlyGuy's HLS selection (proxy.py), with the lines around the patched branch as they are.
PROXY_TEXT = """\
class Proxy:
    def keep(self, streams, video, selected=None):
        if selected:
            pass
        elif any(x['compatible'] and x['res_ok'] for x in streams):
            # skip quality, remove non-ok streams
            adjust = 0
            for stream in streams:
                if not stream['compatible'] or not stream['res_ok']:
                    video.pop(stream['index']-adjust)
                    adjust += 1
        return video
"""


def patch(exe: Path, addons: Path) -> int:
    return subprocess.run([str(exe), "patch-addons", str(addons)], check=False).returncode  # noqa: S603 - our own build


def write(addons: Path, relative: Path, text: str) -> Path:
    path = addons / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def streams(cap_mbit: float, *mbits: float, compatible: tuple[bool, ...] = ()) -> list[dict]:
    """Streams as SlyGuy builds them: res_ok is whether the stream fits under the cap."""
    return [
        {
            "bandwidth": int(m * 1_000_000),
            "index": i,
            "compatible": compatible[i] if compatible else True,
            "res_ok": m * 1_000_000 <= cap_mbit * 1_000_000,
        }
        for i, m in enumerate(mbits)
    ]


def kept(proxy: Path, found: list[dict]) -> list[float]:
    space: dict = {}
    exec(compile(proxy.read_text(encoding="utf-8"), str(proxy), "exec"), space)  # noqa: S102 - our fake add-on
    video = [s["bandwidth"] / 1_000_000 for s in found]
    return space["Proxy"]().keep(found, video)


@pytest.fixture
def addons(tmp_path: Path) -> Path:
    write(tmp_path, GUI, GUI_TEXT)
    write(tmp_path, PROXY, PROXY_TEXT)
    write(tmp_path, CBC, CBC_TEXT)
    return tmp_path


def test_unpatched_slyguy_keeps_every_stream_under_a_too_low_cap(addons):
    # The fault itself, on SlyGuy's own code: a cap of 0.5 below the lowest stream lifts the cap.
    assert kept(addons / PROXY, streams(0.5, 0.7, 1.5, 3.0)) == [0.7, 1.5, 3.0]


def test_a_cap_below_every_stream_keeps_only_the_lowest(exe, addons):
    assert patch(exe, addons) == 0
    assert kept(addons / PROXY, streams(0.5, 3.0, 0.7, 1.5)) == [0.7]


def test_the_lowest_kept_is_a_compatible_one(exe, addons):
    assert patch(exe, addons) == 0
    found = streams(0.5, 0.4, 0.7, 1.5, compatible=(False, True, True))
    assert kept(addons / PROXY, found) == [0.7]


def test_backup_streams_at_the_lowest_bandwidth_are_all_kept(exe, addons):
    assert patch(exe, addons) == 0
    assert kept(addons / PROXY, streams(0.5, 0.7, 1.5, 0.7)) == [0.7, 0.7]


def test_a_cap_some_streams_fit_under_is_unchanged(exe, addons):
    assert patch(exe, addons) == 0
    assert kept(addons / PROXY, streams(1.6, 0.7, 1.5, 3.0)) == [0.7, 1.5]


def test_no_compatible_stream_removes_nothing(exe, addons):
    assert patch(exe, addons) == 0
    found = streams(0.5, 0.7, 1.5, compatible=(False, False))
    assert kept(addons / PROXY, found) == [0.7, 1.5]


def test_the_other_patches_are_applied(exe, addons):
    assert patch(exe, addons) == 0
    assert "float(settings.get('max_bandwidth', 0) or 0)" in (addons / GUI).read_text(
        encoding="utf-8"
    )
    assert "'User-Agent': 'Mozilla/5.0'" in (addons / CBC).read_text(encoding="utf-8")


def test_a_second_run_changes_nothing(exe, addons):
    assert patch(exe, addons) == 0
    once = {p: (addons / p).read_text(encoding="utf-8") for p in (GUI, PROXY, CBC)}
    assert patch(exe, addons) == 0
    assert {p: (addons / p).read_text(encoding="utf-8") for p in (GUI, PROXY, CBC)} == once


def test_missing_add_ons_are_skipped(exe, tmp_path):
    write(tmp_path, PROXY, PROXY_TEXT)
    assert patch(exe, tmp_path) == 0
    assert "TvShell:" in (tmp_path / PROXY).read_text(encoding="utf-8")


def test_patch_addons_without_a_directory_is_an_error(exe):
    assert subprocess.run([str(exe), "patch-addons"], check=False).returncode == 254  # noqa: S603 - our own build
