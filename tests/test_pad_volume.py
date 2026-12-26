"""Windows' volume from the controller, and Steam's screenshot off that button (``PadVolume`` and
``ScreenshotButton`` in helper/TvShell.cs).

Asked on 2026-12-25: hold Screenshot, push the right stick up or down, and Windows' own volume
moves whichever app has focus. No test here changes the volume of the PC it runs on: the steps go
to a window that keeps them.
"""

from __future__ import annotations

import subprocess

import pytest

COVERS = (
    "PadVolume.Push",
    "PadVolume.Every",
    "PadVolume.Takes",
    "PadVolume.Centred",
    "PadVolume.On",
    "PadVolume.Now",
    "PadVolume.Use",
    "PadVolume.Step",
    "PadVolume.Start",
    "PadVolume.Cli",
    "mode:pad-volume",
    "ScreenshotButton.Without",
    "ScreenshotButton.Clear",
    "ScreenshotButton.Cli",
    "mode:screenshot-button",
    "Audio.Volume",
)

CAPTURE = 0x20
UP, DOWN = "command 10", "command 9"  # APPCOMMAND_VOLUME_UP, APPCOMMAND_VOLUME_DOWN


def full(shared: int = 0, y: int = 2048, x: int = 2048, right: int = 0) -> str:
    """A 0x30 full report with the right stick at ``x``, ``y`` (12 bits, up is more)."""
    stick = [x & 0xFF, (x >> 8) | ((y & 0xF) << 4), y >> 4]
    return bytes([0x30, 0, 0x90, right, shared, 0, 0, 0x08, 0x80, *stick]).hex()


def simple(shared: int = 0, y: int = 0x8000) -> str:
    """A 0x3F simple report with the right stick at ``y`` (16 bits, down is more)."""
    centre = [0x00, 0x80]
    return bytes([0x3F, 0, shared, 8, *centre * 3, y & 0xFF, y >> 8]).hex()


def run(exe, *args: str) -> tuple[int, str]:
    done = subprocess.run(  # noqa: S603 - our own build
        [str(exe), *args], capture_output=True, text=True, check=False, timeout=60
    )
    return done.returncode, done.stdout.strip()


@pytest.mark.parametrize(
    ("report", "want"),
    [
        (full(CAPTURE, 3500), "100 50"),
        (full(CAPTURE, 600), "-100 50"),
        (full(CAPTURE, 2048 + 950), "50 225"),  # half way: slower
        (full(CAPTURE, 2048 + 400), "0 400"),  # drift
        (full(CAPTURE), "0 400"),
        (full(0, 3500), "0 400"),  # without Screenshot the stick is the app's
        (full(0x10, 3500), "0 400"),  # Home is not Screenshot
        # On the desk Steam leaves the controller in simple reports, where down is the larger.
        (simple(CAPTURE, 0x0800), "100 50"),
        (simple(CAPTURE, 0xF800), "-100 50"),
        (simple(CAPTURE), "0 400"),
        (simple(0, 0x0800), "0 400"),
        ("21" + "00" * 11, "unknown"),
        ("3f002008", "unknown"),
    ],
)
def test_push_and_pace(exe, report, want):
    assert run(exe, "pad-volume", "push", report) == (0, want)


@pytest.mark.parametrize(
    ("prev", "report", "want", "why"),
    [
        (full(CAPTURE), full(CAPTURE, 3500), 1, "only the volume's stick"),
        (full(0), full(0, 3500), 0, "the stick alone is a press as before"),
        (full(CAPTURE), full(CAPTURE, 3500, right=0x08), 0, "A pressed with it is a press"),
        (full(CAPTURE, 3500), full(CAPTURE, 3500), 0, "held, no press at all"),
        ("-", full(CAPTURE, 3500), 1, "the first report"),
        (simple(CAPTURE), simple(CAPTURE, 0x0800), 0, "a simple report's stick is no press"),
    ],
)
def test_the_volume_moves_no_focus(exe, prev, report, want, why):
    assert run(exe, "pad-volume", "takes", prev, report)[0] == want, why


def steps(exe, ms: int, *reports: str) -> str:
    code, said = run(exe, "pad-volume", "use", str(ms), *reports)
    assert code == 0
    return said


def test_a_tap_is_one_step(exe):
    assert steps(exe, 60, full(CAPTURE, 2048 + 600), full(CAPTURE)) == "+"


def test_further_is_faster_and_down_is_down(exe):
    slow = steps(exe, 900, full(CAPTURE, 2048 + 600), full(CAPTURE))
    fast = steps(exe, 900, full(CAPTURE, 600), full(CAPTURE))
    assert set(slow) == {"+"} and set(fast) == {"-"}
    assert len(fast) >= 2 * len(slow)


def test_letting_go_of_screenshot_stops_it(exe):
    assert steps(exe, 60, full(CAPTURE, 2048 + 600), full(0, 3500), full(0, 3500)) == "+"


def test_a_controller_gone_mid_push_stops(exe):
    # The last report has the stick fully up, and nothing follows: 1.5 s at most, 30 steps.
    assert 5 <= len(steps(exe, 3000, full(CAPTURE, 3500))) <= 32


@pytest.mark.parametrize(("y", "want"), [(3500, UP), (600, DOWN)])
def test_the_steps_are_windows_volume_commands(exe, y, want):
    code, said = run(exe, "pad-volume", "sent", full(CAPTURE, y))
    *commands, line = said.splitlines()
    assert code == 0
    assert set(commands) == {want}
    ups = len(commands) if want == UP else 0
    assert line.endswith(f" %, {ups} steps up and {len(commands) - ups} down, focus a test")


@pytest.mark.parametrize("args", [(), ("push",), ("real", "sideways"), ("use", "x", "30")])
def test_pad_volume_usage(exe, args):
    assert run(exe, "pad-volume", *args)[0] == 254


def test_the_volume_is_read(exe):
    code, said = run(exe, "audio", "volume")
    assert code == 0
    assert -1 <= int(said) <= 100  # -1: a machine with no sound output


SCREENSHOT = "controller_action SCREENSHOT"


def button(name: str, *bindings: str) -> str:
    """One button of a layout, as Steam writes it."""
    lines = "".join(f'\t\t\t\t\t\t\t"binding"\t\t"{b}"\n' for b in bindings)
    return (
        f'\t\t\t"{name}"\n\t\t\t{{\n\t\t\t\t"bindings"\n\t\t\t\t{{\n{lines}\t\t\t\t}}\n\t\t\t}}\n'
    )


def layouts(root, text: str):
    """The template Steam gives a tile with no layout, and one of the person's own."""
    template = root / "controller_base/templates/controller_switch_pro_gamepad_joystick.vdf"
    own = root / "steamapps/common/Steam Controller Configs/1/config/youtube"
    for path in (template, own / "controller_switch_pro.vdf"):
        path.parent.mkdir(parents=True)
        path.write_bytes(text.encode("utf-8"))
    return template, own / "controller_switch_pro.vdf"


def test_steams_screenshot_comes_off_the_button_and_the_size_stays(exe, tmp_path):
    before = button("button_a", "xinput_button a") + button("button_capture", f"{SCREENSHOT}, , ")
    paths = layouts(tmp_path, before + "é")
    assert run(exe, "screenshot-button", str(tmp_path)) == (0, "2")
    for path in paths:
        after = path.read_bytes()
        assert len(after) == len((before + "é").encode("utf-8"))  # Steam checks its files' sizes
        text = after.decode("utf-8")
        assert SCREENSHOT not in text
        assert '"binding"\t\t"controller_action empty_binding, , "' in text
        assert text.startswith(button("button_a", "xinput_button a"))
    assert run(exe, "screenshot-button", str(tmp_path)) == (0, "0")


def test_every_screenshot_on_the_button_goes(exe, tmp_path):
    template, _ = layouts(tmp_path, button("button_capture", SCREENSHOT, SCREENSHOT))
    run(exe, "screenshot-button", str(tmp_path))
    assert SCREENSHOT not in template.read_text(encoding="utf-8")


def test_another_button_or_another_use_is_left(exe, tmp_path):
    text = button("button_capture", "controller_action SHOW_KEYBOARD") + button(
        "button_x", SCREENSHOT
    )
    template, _ = layouts(tmp_path, text)
    assert run(exe, "screenshot-button", str(tmp_path)) == (0, "0")
    assert template.read_bytes() == text.encode("utf-8")


def test_no_steam_there(exe, tmp_path):
    assert run(exe, "screenshot-button", str(tmp_path)) == (0, "0")
    assert run(exe, "screenshot-button")[0] == 254
