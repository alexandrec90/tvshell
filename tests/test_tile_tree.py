"""The game's tile closes everything it started when the game ends (``TileTree``).

Steam counts a tile as running while anything it started is alive. Closing the store launcher
by its process name left a helper it had started under another name alive for hours
(2026-11-28 14:26-17:35): Steam listed the game as running, its tile would not start again,
and Home's menu went unseen. The walk is tested through ``tile-tree <root> <pid:parent:start>...``
and the close through ``close-tree <pid>`` against a real Python process and its child.
"""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

COVERS = (
    "TileTree.Descendants",
    "TileTree.CloseDescendants",
    "TileTree.Describe",
    "TileTree.Cli",
    "TileTree.CloseCli",
    "mode:tile-tree",
    "mode:close-tree",
)

USAGE = 254


def tree(exe, *args: str) -> tuple[int, str]:
    done = subprocess.run(  # noqa: S603 - our own build
        [str(exe), "tile-tree", *args], capture_output=True, text=True, check=False, timeout=30
    )
    return done.returncode, done.stdout.strip()


def test_finds_children_and_their_children(exe):
    """Regression: the store's helper, a grandchild of the launcher, outlived the tile."""
    # 1 the launcher, 2 the store launcher, 3 its helper, 4 someone else's process.
    assert tree(exe, "1", "1:0:10", "2:1:20", "3:2:30", "4:9:15") == (0, "2,3")


@pytest.mark.parametrize(
    ("args", "want", "why"),
    [
        (("1", "1:0:10", "5:1:5"), "", "started before the root: a reused id, not its child"),
        (("1", "2:1:20"), "", "the root is not running"),
        (("1", "1:0:10"), "", "nothing started"),
        (("1", "1:2:10", "2:1:10"), "2", "a parent loop ends"),
        (("1", "1:0:10", "2:1:20", "3:2:15"), "2", "a grandchild older than its parent"),
    ],
)
def test_leaves_out_what_the_root_did_not_start(exe, args, want, why):
    assert tree(exe, *args) == (0, want), why


@pytest.mark.parametrize("args", [(), ("x",), ("1", "2:1"), ("1", "2:1:x")])
def test_tile_tree_usage(exe, args):
    assert tree(exe, *args)[0] == USAGE


PARENT = (
    "import os, subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
    "print(os.getpid(), flush=True)\n"
    "child.wait()\n"
    "print('child gone', flush=True)\n"
    "time.sleep(120)\n"
)


def test_close_tree_closes_the_children_and_leaves_the_root(exe):
    # The parent prints its own pid: a virtualenv's python.exe is a stub that starts the real
    # interpreter as its child, so the stub's pid is not the process that starts the child.
    parent = subprocess.Popen(  # noqa: S603 - this interpreter on our own script
        [sys.executable, "-c", PARENT], stdout=subprocess.PIPE, text=True
    )
    try:
        assert parent.stdout is not None
        root = parent.stdout.readline().strip()
        began = time.monotonic()
        done = subprocess.run([str(exe), "close-tree", root], check=False, timeout=30)  # noqa: S603 - our own build
        assert done.returncode == 0
        assert parent.stdout.readline().strip() == "child gone"
        assert time.monotonic() - began < 60, "the child slept out its two minutes: not closed"
        assert parent.poll() is None
    finally:
        parent.kill()


@pytest.mark.parametrize("args", [(), ("x",), ("1", "2")])
def test_close_tree_usage(exe, args):
    done = subprocess.run([str(exe), "close-tree", *args], check=False, timeout=30)  # noqa: S603 - our own build
    assert done.returncode == USAGE
