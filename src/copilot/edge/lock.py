"""One edge process per database. The lock vanishes with the process, even after a crash."""

from __future__ import annotations

import sys
from pathlib import Path


class AlreadyRunning(RuntimeError):
    pass


def acquire(db_path: str | Path):
    """Return a handle that holds the lock until it is closed."""
    path = Path(f"{db_path}.edge.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise AlreadyRunning(f"another edge process is already using {db_path}") from None
    return handle
