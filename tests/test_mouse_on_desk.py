"""The mouse stays on the desk, wherever the game is (``Helper.KeepMouseOnDesk``).

Regression, 2026-12-11: ``KeepMouseOnDesk`` stood aside while the game was on the TV and
focused, the game clipped the cursor to its own window on the plasma, and nothing on either
desk monitor could be reached with the mouse. The method reads the real cursor clip, so this
reads its source: it must not consult where the game is or what has focus.
"""

from __future__ import annotations

import re
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "helper" / "TvShell.cs"


def method_body(text: str, name: str) -> str:
    start = re.search(rf"void {name}\(\)\s*\{{", text)
    assert start, f"{name} not found in {SOURCE.name}"
    depth, i = 1, start.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[start.end() : i - 1]


def code_only(body: str) -> str:
    return "\n".join(line.split("//", 1)[0] for line in body.splitlines())


def test_the_game_never_keeps_the_mouse():
    body = code_only(method_body(SOURCE.read_text(encoding="utf-8"), "KeepMouseOnDesk"))
    for name in ("gameScreen", "gameHwnd", "GetForegroundWindow"):
        assert name not in body, f"KeepMouseOnDesk reads {name}: the mouse must stay on the desk"
    assert "ClipCursor" in body
