"""Who may see what.

A monitor needs no passcode and reaches only the resident endpoints of its own home.
With several homes, a screen is connected to one of them once, with a code from the
dashboard (building.py). Everything technical, and every setting of the building, needs
the dashboard passcode. The server decides this for each request: hiding a button is
never the only protection.
"""

from __future__ import annotations

import hmac
import secrets
import threading
import time

COOKIE = "copilot_session"
MONITOR_COOKIE = "copilot_monitor"
MONITOR_S = 365 * 24 * 3600
SESSION_S = 12 * 3600
MAX_TRIES, TRY_WINDOW_S = 5, 60.0
MIN_LENGTH = 6


class NoPasscode(RuntimeError):
    """The dashboard stays closed until a passcode is set. There is no default."""


class TooManyTries(RuntimeError):
    pass


class Tries:
    """Slows down guessing: a few wrong tries a minute, for everyone together."""

    def __init__(self, now=time.monotonic):
        self._now, self._failures = now, []

    def check(self) -> None:
        self._failures = [t for t in self._failures if self._now() - t < TRY_WINDOW_S]
        if len(self._failures) >= MAX_TRIES:
            raise TooManyTries

    def failed(self) -> None:
        self._failures.append(self._now())


class Access:
    def __init__(self, passcode: str | None, now=time.monotonic):
        if passcode and len(passcode) < MIN_LENGTH:
            raise ValueError(f"COPILOT_PASSCODE needs at least {MIN_LENGTH} characters")
        self._passcode = passcode or None
        self._now = now
        self._sessions: dict[str, float] = {}     # in memory, so restarting the api signs everyone out
        self._tries = Tries(now)
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return self._passcode is not None

    def sign_in(self, passcode: str) -> str | None:
        """A session token, or None when the passcode is wrong."""
        if self._passcode is None:
            raise NoPasscode
        with self._lock:
            now = self._now()
            self._tries.check()
            if not hmac.compare_digest(passcode.encode("utf-8"), self._passcode.encode("utf-8")):
                self._tries.failed()
                return None
            self._sessions = {k: v for k, v in self._sessions.items() if v > now}
            token = secrets.token_urlsafe(32)
            self._sessions[token] = now + SESSION_S
            return token

    def is_staff(self, token: str | None) -> bool:
        with self._lock:
            return token is not None and self._sessions.get(token, 0) > self._now()

    def sign_out(self, token: str | None) -> None:
        with self._lock:
            self._sessions.pop(token, None)
