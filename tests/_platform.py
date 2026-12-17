"""What this machine can do, for the Python suites: import it from a test (tests/ is on sys.path
when a suite runs as a script).

    from _platform import SYMLINKS, skip
    if SYMLINKS:
        link.symlink_to(target)
        ...checks that need the link...
    else:
        skip("a symlinked note is not followed", "this system cannot make symlinks")

SYMLINKS is False where an ordinary user cannot create a symlink: Windows without Developer Mode.
There Git checks a symlink out as a plain file and nothing the user runs can make one, so the
symlink defences the skipped cases check cannot be reached; the Linux CI runs them.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

WINDOWS = os.name == "nt"


def _can_symlink() -> bool:
    with tempfile.TemporaryDirectory(prefix="devwb-symlink-probe.") as tmp:
        target = Path(tmp) / "target"
        target.write_text("x", encoding="utf-8")
        try:
            (Path(tmp) / "link").symlink_to(target)
        except (OSError, NotImplementedError):
            return False
        return True


SYMLINKS = _can_symlink()
NO_SYMLINKS = "this system cannot make symlinks"


def skip(name: str, why: str = NO_SYMLINKS) -> None:
    """A case this platform cannot run: printed, counted neither as a pass nor as a failure."""
    print(f"  \033[33mskip\033[0m {name} ({why})", flush=True)
