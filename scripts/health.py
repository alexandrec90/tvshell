#!/usr/bin/env python3
"""The TV's runtime health, as devkit's runtime health job runs it on this PC.

The contract is the runtime health section of `.claude/rules/local-e2e.md`: devkit runs
this every half hour, right after `scripts/deploy.py`, in a detached tree at origin's tip,
with the machine's Python and `DEVKIT_HEALTH=1`. Exit 0 is healthy, anything else is not;
each problem is a `FAILED <id>` line whose id is the kind and where it happened, never a
time, a count or a pid; the window opens at `DEVKIT_HEALTH_SINCE` when the job sets it;
the evidence is `logs/runtime-health.json` in the tree; a PC that never ran the helper is
healthy. The logic is `tvshell/health.py`'s; this only reaches it.

Stdlib only, and so is everything it imports: it runs with the machine's Python, not
this repository's `.venv`, so it puts the tree's root on `sys.path` itself.

    python scripts/health.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tvshell import health  # only once the tree's root is on sys.path

    return health.main(argv)


if __name__ == "__main__":
    sys.exit(main())
