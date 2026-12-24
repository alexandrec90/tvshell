"""Windows' startup entry for the helper (``tvshell/startup.py``), with HKCU faked by a dict."""

from __future__ import annotations

from pathlib import Path

import pytest

from tvshell import startup

EXE = Path("C:/Users/someone/TvShell/TvShell.exe")
WANTED = f'"{EXE}"'
ON = bytes([2]) + bytes(11)
OFF = bytes([3]) + bytes(11)


class FakeHkcu:
    """HKCU as {(key, name): value}; `writes` records every write."""

    def __init__(self, values: dict[tuple[str, str], object] | None = None) -> None:
        self.values = dict(values or {})
        self.writes: list[tuple[str, str, str]] = []

    def registry(self) -> startup.Registry:
        return startup.Registry(read=self.read, write=self.write)

    def read(self, key: str, name: str) -> object | None:
        return self.values.get((key, name))

    def write(self, key: str, name: str, value: str) -> None:
        self.writes.append((key, name, value))
        self.values[(key, name)] = value


def run_entry(value: object) -> FakeHkcu:
    return FakeHkcu({(startup.RUN_KEY, startup.NAME): value})


def test_command_quotes_the_exe_and_passes_no_argument():
    # no argument is the tray helper; any argument would start a launcher
    assert startup.command(EXE) == WANTED


def test_ensure_writes_a_missing_entry():
    # regression: the entry had gone, a reboot left the TV without the helper all evening
    hkcu = FakeHkcu()
    said = startup.ensure(EXE, hkcu.registry())
    assert hkcu.writes == [(startup.RUN_KEY, "TvShell", WANTED)]
    assert "now starts" in said and "there was none" in said


def test_ensure_repoints_an_entry_that_starts_something_else():
    hkcu = run_entry('"D:/old checkout/TvShell.exe"')
    said = startup.ensure(EXE, hkcu.registry())
    assert hkcu.writes == [(startup.RUN_KEY, "TvShell", WANTED)]
    assert "old checkout" in said


def test_ensure_leaves_a_right_entry_unwritten():
    hkcu = run_entry(WANTED)
    assert "now" not in startup.ensure(EXE, hkcu.registry())
    assert hkcu.writes == []


def test_ensure_leaves_task_managers_choice_alone():
    # switching it off in Task Manager is someone's decision; verify reports it instead
    hkcu = FakeHkcu(
        {(startup.RUN_KEY, startup.NAME): WANTED, (startup.APPROVED_KEY, "TvShell"): OFF}
    )
    startup.ensure(EXE, hkcu.registry())
    assert hkcu.writes == []
    assert hkcu.values[(startup.APPROVED_KEY, "TvShell")] == OFF


@pytest.mark.parametrize(
    ("approval", "off"),
    [
        (None, False),
        (ON, False),
        (bytes([6]) + bytes(11), False),
        (OFF, True),
        (bytes([1]) + bytes(11), True),
        (b"", False),
        ("text", False),
    ],
)
def test_switched_off_reads_the_first_byte(approval, off):
    assert startup.switched_off(approval) is off


def test_check_passes_with_the_entry_in_place():
    ok, detail = startup.check(EXE, run_entry(WANTED).registry())
    assert ok and str(EXE) in detail


def test_check_passes_with_task_manager_saying_on():
    hkcu = FakeHkcu(
        {(startup.RUN_KEY, startup.NAME): WANTED, (startup.APPROVED_KEY, "TvShell"): ON}
    )
    assert startup.check(EXE, hkcu.registry())[0]


def test_check_fails_without_an_entry():
    ok, detail = startup.check(EXE, FakeHkcu().registry())
    assert not ok and "no startup entry" in detail


def test_check_fails_on_an_entry_that_starts_something_else():
    ok, detail = startup.check(EXE, run_entry('"D:/elsewhere/TvShell.exe"').registry())
    assert not ok and "elsewhere" in detail


def test_check_takes_switched_off_as_the_owners_choice():
    hkcu = FakeHkcu(
        {(startup.RUN_KEY, startup.NAME): WANTED, (startup.APPROVED_KEY, "TvShell"): OFF}
    )
    ok, detail = startup.check(EXE, hkcu.registry())
    assert ok and "switched off" in detail


def test_check_still_fails_a_wrong_entry_that_is_switched_off():
    hkcu = FakeHkcu({(startup.APPROVED_KEY, "TvShell"): OFF})
    assert not startup.check(EXE, hkcu.registry())[0]


def test_is_off_reads_the_approval():
    assert startup.is_off(FakeHkcu({(startup.APPROVED_KEY, "TvShell"): OFF}).registry())
    assert not startup.is_off(FakeHkcu({(startup.APPROVED_KEY, "TvShell"): ON}).registry())
    assert not startup.is_off(FakeHkcu().registry())


def test_off_windows_nothing_is_read_and_a_write_is_refused(monkeypatch):
    # The real registry is never touched by a test; this is the branch CI's Linux runs.
    monkeypatch.setattr(startup.sys, "platform", "linux")
    assert startup.read_value(startup.RUN_KEY, startup.NAME) is None
    with pytest.raises(OSError, match="registry"):
        startup.write_value(startup.RUN_KEY, startup.NAME, WANTED)
