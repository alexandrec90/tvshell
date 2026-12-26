"""The controller's right stick, taken off Kodi's own volume.

Kodi's ``joystick.xml`` turns its volume up and down with the right stick on every screen.
With Screenshot held that stick moves Windows' volume (``PadVolume`` in the helper), and the
owner had Kodi's taken off it (2026-12-25): both moving at once left Kodi quiet for good.
Kodi reads every file in the profile's ``keymaps`` folder over its own, so this is a file of
ours beside the owner's, and every deploy writes it (:func:`ensure`). Kodi reads it when it
starts.
"""

from __future__ import annotations

import os
from pathlib import Path

NAME = "tvshell-right-stick.xml"
KEYMAP = """\
<?xml version="1.0" encoding="UTF-8"?>
<!-- TvShell's: the right stick does not change Kodi's volume (tvshell/kodi_keymap.py). -->
<keymap>
  <global>
    <joystick profile="game.controller.default">
      <rightstick direction="up">noop</rightstick>
      <rightstick direction="down">noop</rightstick>
      <rightstick direction="left">noop</rightstick>
      <rightstick direction="right">noop</rightstick>
    </joystick>
  </global>
</keymap>
"""


def default_profile() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Kodi" / "userdata"


def ensure(profile: Path) -> bool | None:
    """Write :data:`KEYMAP` into ``profile``'s keymaps. True when it changed the file, False
    when it held, None when there is no Kodi profile there."""
    if not profile.is_dir():
        return None
    path = profile / "keymaps" / NAME
    if path.exists() and path.read_text(encoding="utf-8") == KEYMAP:
        return False
    path.parent.mkdir(exist_ok=True)
    path.write_text(KEYMAP, encoding="utf-8", newline="\n")
    return True
