"""Windows starts the helper at sign-in: the HKCU ``Run`` value ``TvShell``.

Nothing wrote that value before: it had been set by hand once, and when it went, a
reboot left the TV with no helper for the rest of the evening and nothing said so. So the
deploy writes it on every run (`ensure`), and ``tvshell.verify`` reports it missing or
pointing elsewhere (`check`).

Windows' Startup apps list switches an entry off without touching ``Run``: it records the
choice under ``Explorer\\StartupApproved\\Run``, a binary value whose first byte is odd when
the entry is off. That is the owner's to work, and off is not a fault: this PC is short of
memory and the TV is not always wanted (2026-12-24). `ensure` leaves the choice alone, and
a helper that is not running while it is off (`is_off`) is neither restarted by a deploy
nor reported by the checks.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

if sys.platform == "win32":
    import winreg

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
NAME = "TvShell"


def command(exe: Path) -> str:
    """The ``Run`` value that starts `exe` as the tray helper (no argument). Pure."""
    return f'"{exe}"'


def read_value(key: str, name: str) -> object | None:
    """HKCU `key`'s value `name`, or None when the key or the value is absent.

    The registry calls sit inside ``if sys.platform == "win32":``, not after an early
    return: mypy honours only that form when it checks on another platform, and the CI
    lint runs on Linux, where ``winreg`` is not defined.
    """
    if sys.platform == "win32":
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                value, _kind = winreg.QueryValueEx(handle, name)
        except FileNotFoundError:
            return None
        return value
    return None


def write_value(key: str, name: str, value: str) -> None:
    """Set HKCU `key`'s value `name` to the string `value`, creating the key if need be."""
    if sys.platform == "win32":
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as handle:
            winreg.SetValueEx(handle, name, 0, winreg.REG_SZ, value)
        return
    raise OSError("the startup entry is a Windows registry value")


@dataclass(frozen=True)
class Registry:
    """How this module reaches HKCU. The tests put a dict behind it."""

    read: Callable[[str, str], object | None] = read_value
    write: Callable[[str, str, str], None] = write_value


def switched_off(approval: object | None) -> bool:
    """Whether a ``StartupApproved`` value says Task Manager switched the entry off. Pure.

    No value means never switched, so on.
    """
    return isinstance(approval, bytes) and len(approval) > 0 and approval[0] % 2 == 1


def is_off(registry: Registry | None = None) -> bool:
    """Whether the owner switched the helper off in Windows' Startup apps."""
    registry = registry or Registry()
    return switched_off(registry.read(APPROVED_KEY, NAME))


def ensure(exe: Path, registry: Registry | None = None) -> str:
    """Point the startup entry at `exe`; returns what was done, for the deploy's output."""
    registry = registry or Registry()
    wanted = command(exe)
    found = registry.read(RUN_KEY, NAME)
    if found == wanted:
        return f"startup: Windows starts {exe} at sign-in"
    registry.write(RUN_KEY, NAME, wanted)
    was = "there was none" if found is None else f"it was {found!r}"
    return f"startup: Windows now starts {exe} at sign-in ({was})"


def check(exe: Path, registry: Registry | None = None) -> tuple[bool, str]:
    """Whether the startup entry is right, and what is wrong when it is not. Switched off in
    Startup apps is right: the owner's choice."""
    registry = registry or Registry()
    wanted = command(exe)
    found = registry.read(RUN_KEY, NAME)
    if found is None:
        return False, f"no startup entry: HKCU\\{RUN_KEY} has no {NAME} value"
    if found != wanted:
        return False, f"the startup entry starts {found!r}, not {wanted}"
    if is_off(registry):
        return True, "switched off in Windows' Startup apps, the owner's choice"
    return True, f"Windows starts {exe} at sign-in"
