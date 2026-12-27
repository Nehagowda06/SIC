"""Time. Intervals use the monotonic clock; wall time is only for display."""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def boot_id() -> str:
    """Identifies this boot, so monotonic times are never compared across restarts."""
    if sys.platform == "linux":
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    if sys.platform == "win32":  # development laptops only
        import winreg

        key = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                return f"win-{winreg.QueryValueEx(k, 'BootId')[0]}"
        except OSError:
            pass
    return f"host-{int(time.time() - time.monotonic()) // 600}"


def clock_synced() -> bool:
    """Whether wall time can be trusted. Most Pi models have no real-time clock."""
    if os.environ.get("COPILOT_CLOCK") == "trusted":      # a hosted server keeps the time, but a container cannot tell
        return True
    if sys.platform == "linux":
        return Path("/run/systemd/timesync/synchronized").exists()
    return True


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Clock:
    """Real time. Tests substitute their own object with the same three methods."""

    boot_id = property(lambda self: boot_id())

    def mono_ns(self) -> int:
        return time.monotonic_ns()

    def utc(self) -> str:
        return utc_now()

    def synced(self) -> bool:
        return clock_synced()
