"""Home over a TV app Steam cannot draw its menu in (``BigPictureMenu`` in helper/TvShell.cs).

On 2026-12-25 15:09:53 Home over Tubi showed nothing: Steam has no overlay in its Chrome and
opened the menu in Big Picture, behind the film. The helper brings Big Picture forward and goes
back to the app when the menu closes. Tested through the exe's ``big-picture-menu`` mode, none of
which moves the focus of the PC the tests run on.
"""

from __future__ import annotations

import subprocess

import pytest

COVERS = (
    "BigPictureMenu.State",
    "BigPictureMenu.Plan",
    "BigPictureMenu.Pad",
    "BigPictureMenu.Read",
    "BigPictureMenu.Over",
    "BigPictureMenu.Where",
    "BigPictureMenu.Watch",
    "BigPictureMenu.Cli",
    "mode:big-picture-menu",
)

MODE = "big-picture-menu"
UNKNOWN, CLOSED, SHOWN = "-1", "0", "1"

# Steam's own lines, 2026-12-25: Big Picture's menu (popup 67) made at 14:28:22, and shown at
# 15:56:08, the second Tubi closed in front of it. A game's overlay (popup 45) has a view of its own.
BP_CREATED = (
    "[2026-12-25 14:28:22] SP Shared JS Context-'SharedJSCo': CreatingViewPopup 18 "
    "name:MainMenu_uid67 browser:65536 popup:4390921 type:6: url:about:blank?parentpopup=67\n"
)
BP_SHOWN = "[2026-12-25 15:56:08] MainMenu_uid67-'MainMenu_u': WasHidden 0: (0, 0) 236x769\n"
BP_HIDDEN = "[2026-12-25 15:56:12] MainMenu_uid67-'MainMenu_u': WasHidden 1: (0, 0) 236x769\n"
GAME_CREATED = (
    "[2026-12-11 16:37:51] SP Shared JS Context-'SharedJSCo': CreatingPopup "
    "name:gamepadoverlay_uid27936 browser:2883596 parent:0 pid:27936 type:0 flags:4354: \n"
    "[2026-12-11 16:37:52] SP Shared JS Context-'SharedJSCo': CreatingViewPopup 8 "
    "name:MainMenu_uid45 browser:2883596 popup:2949133 type:6: url:about:blank?parentpopup=45\n"
)
GAME_SHOWN = "[2026-12-11 16:40:10] MainMenu_uid45-'MainMenu_u': WasHidden 0: (0, 0) 236x768\n"
QUICK = "[2026-12-25 15:56:08] QuickAccess_uid67-'QuickAcces': WasHidden 0: (0, 0) 1x1\n"


def run(exe, *args: str) -> tuple[int, list[str]]:
    done = subprocess.run(  # noqa: S603 - our own build
        [str(exe), MODE, *args], capture_output=True, text=True, check=False, timeout=60
    )
    return done.returncode, done.stdout.splitlines()


@pytest.mark.parametrize(
    ("since", "want"),
    [
        ("", UNKNOWN),
        (BP_SHOWN, SHOWN),
        (BP_SHOWN + BP_HIDDEN, CLOSED),
        (BP_HIDDEN + BP_SHOWN, SHOWN),
        (GAME_SHOWN, UNKNOWN),  # a game's own menu, not Big Picture's
        (BP_HIDDEN + GAME_SHOWN, CLOSED),
        (QUICK, UNKNOWN),
    ],
)
def test_state(exe, tmp_path, since, want):
    text, whole = tmp_path / "since.txt", tmp_path / "whole.txt"
    text.write_text(since, encoding="utf-8")
    whole.write_text(BP_CREATED + GAME_CREATED + since, encoding="utf-8")
    assert run(exe, "state", str(text), str(whole)) == (0, [want])


@pytest.mark.parametrize(
    ("held", "want"),
    [
        (["Home", "-"], "Home alone"),
        (["Home", "-", "D", "Home+Up"], "Home with others"),
        (["Home", "Home+LS-up", "Home", "-"], "Home with others"),  # Steam's volume shortcut
        (["A+Home", "Home"], "Home with others"),
        (["Home+B", "-", "Home", "-"], "Home alone"),  # the next press starts afresh
        (["Home", "-", "Down", "-", "A", "-"], "A alone"),
        (["A", "-", "Down", "LS-down", "-"], "A alone"),  # moving in the menu picks nothing
        (["A", "-", "B"], "B alone"),
    ],
)
def test_what_the_controller_did_last(exe, held, want):
    assert run(exe, "pad", *held) == (0, [want])


BP, APP, ELSEWHERE, GONE = 0, 1, 2, 3


def look(menu: str, last: str, where: int = BP) -> str:
    return f"{menu},{last},{where}"


def test_home_or_b_closing_the_menu_goes_back_to_the_film(exe):
    for button in ("Home", "B"):
        steps = [look(UNKNOWN, "Home"), look(SHOWN, "Home"), look(CLOSED, button)]
        code, said = run(exe, "watch", *steps)
        assert (code, said) == (0, ["back", "Steam's menu closed -> focused the TV app again"])


def test_something_picked_stays_and_home_twice_goes_back(exe):
    steps = [look(SHOWN, "Home"), look(CLOSED, "A"), look(CLOSED, "B"), look(SHOWN, "Home")]
    code, said = run(exe, "watch", *steps, look(CLOSED, "Home"))
    assert (code, said) == (0, ["back", "Steam's menu closed -> focused the TV app again"])


def test_a_menu_left_closed_is_opened_once(exe):
    # Homes pressed quickly leave Steam's menu closed when Big Picture comes up: 90 looks at
    # 20 ms and more are over the 1.5 s it is given to show by itself.
    code, said = run(exe, "watch", *[look(CLOSED, "Home")] * 90, look(CLOSED, "Home", APP))
    assert (code, said) == (0, ["open", "the TV app has focus again"])


@pytest.mark.parametrize(
    ("where", "want"),
    [
        (APP, "the TV app has focus again"),  # Steam's own Resume
        (GONE, "the TV app closed under Big Picture"),
        (ELSEWHERE, "focus left Big Picture for another window"),
    ],
)
def test_what_ends_the_watch(exe, where, want):
    assert run(exe, "watch", look(SHOWN, "Home"), look(SHOWN, "Home", where)) == (0, [want])


def test_home_held_with_something_else_brings_nothing_up(exe, tmp_path):
    want = "left: Home was held with something else"
    assert run(exe, "over", str(tmp_path / "x"), "Home", "Home+LS-up", "-") == (0, [want])


def test_a_big_picture_that_cannot_take_focus_is_said(exe, tmp_path):
    log = tmp_path / "webhelper.txt"
    log.write_text(BP_SHOWN, encoding="utf-8")
    assert run(exe, "over", str(log), "Home", "-") == (0, ["could not focus Big Picture"])


def test_where_with_the_app_gone(exe):
    assert run(exe, "where", "0", "0") == (0, [str(GONE)])


@pytest.mark.parametrize(
    "args", [(), ("state", "a"), ("state", "a", "b"), ("watch", "1,Home"), ("where", "x", "0")]
)
def test_usage(exe, args):
    assert run(exe, *args)[0] == 254
