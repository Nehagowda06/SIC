"""Quality checks. Each check is a pure function; the class only keeps history.

Flags are attached to readings. They never change a value, and they never
suppress a hazard alert (see edge/safety.py).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from statistics import median

from copilot.contracts import ChannelConfig, Flag, FlagDetail

VALIDATOR_VERSION = "1"


def out_of_range(value: float, cfg: ChannelConfig) -> FlagDetail | None:
    low, high = cfg.range
    if low <= value <= high:
        return None
    return FlagDetail(flag=Flag.OUT_OF_RANGE, detail=f"{value:g} is outside {low:g} to {high:g}")


def spike(value: float, history: Sequence[float], cfg: ChannelConfig) -> FlagDetail | None:
    """Hampel filter looking backwards only.

    The floor keeps ordinary noise from being flagged: a jump smaller than the
    sensor's own stated accuracy says nothing.
    """
    if cfg.spike is None or cfg.state_labels or len(history) < cfg.spike.window:
        return None
    past = list(history)[-cfg.spike.window:]
    mid = median(past)
    mad = 1.4826 * median(abs(v - mid) for v in past)
    floor = cfg.spike.min_delta
    if floor is None:
        floor = max(3 * cfg.resolution, cfg.accuracy or 0)
    limit = max(cfg.spike.k * mad, floor)
    if abs(value - mid) <= limit:
        return None
    return FlagDetail(flag=Flag.SPIKE, detail=f"{value:g} against a recent median of {mid:g}")


def stuck(unchanged_s: float, cfg: ChannelConfig) -> FlagDetail | None:
    if cfg.stuck_after_s is None or unchanged_s < cfg.stuck_after_s:
        return None
    return FlagDetail(flag=Flag.STUCK, detail=f"no change for {unchanged_s:.0f} s")


def drift_candidate(baseline: float | None, recent: Sequence[float], cfg: ChannelConfig) -> FlagDetail | None:
    """One sensor alone cannot tell drift from a real slow change, hence 'candidate'."""
    if cfg.drift is None or baseline is None or not recent:
        return None
    shift = median(recent) - baseline
    if abs(shift) <= cfg.drift.threshold:
        return None
    return FlagDetail(flag=Flag.DRIFT_CANDIDATE, detail=f"{shift:+g} from the starting baseline")


def warming_up(powered_s: float, burn_in_done: bool, cfg: ChannelConfig) -> FlagDetail | None:
    if cfg.burn_in_s > 0 and not burn_in_done:
        return FlagDetail(flag=Flag.WARMING_UP, detail=f"first-use burn-in of {cfg.burn_in_s / 3600:g} h not recorded")
    if powered_s < cfg.warmup_s:
        return FlagDetail(flag=Flag.WARMING_UP, detail=f"{cfg.warmup_s - powered_s:.0f} s of warm-up left")
    return None


def uncalibrated(has_calibration: bool, cfg: ChannelConfig) -> FlagDetail | None:
    if cfg.calibration != "none" or has_calibration:
        return None
    return FlagDetail(flag=Flag.UNCALIBRATED, detail="no calibration on record")


class ChannelValidator:
    """Applies every check to one channel, in order."""

    def __init__(self, cfg: ChannelConfig, *, powered_at_s: float, burn_in_done: bool, has_calibration: bool):
        self.cfg = cfg
        self._powered_at_s = powered_at_s
        self._burn_in_done = burn_in_done
        self._has_calibration = has_calibration
        self._history: deque[float] = deque(maxlen=cfg.spike.window if cfg.spike else 1)
        self._last_value: float | None = None
        self._unchanged_since = 0.0
        self._drift_start: float | None = None
        self._baseline: float | None = None
        self._recent: deque[tuple[float, float]] = deque()

    def warming(self, now_s: float) -> FlagDetail | None:
        return warming_up(now_s - self._powered_at_s, self._burn_in_done, self.cfg)

    def check(self, value: float | None, error: str | None, now_s: float, clock_ok: bool) -> list[FlagDetail]:
        found: list[FlagDetail | None] = [
            self.warming(now_s),
            uncalibrated(self._has_calibration, self.cfg),
            None if clock_ok else FlagDetail(flag=Flag.CLOCK_UNSYNCED, detail="wall time not confirmed"),
        ]
        if value is None:
            found.append(FlagDetail(flag=Flag.READ_FAILED, detail=error or "read failed"))
        else:
            if value != self._last_value:
                self._last_value, self._unchanged_since = value, now_s
            found.append(stuck(now_s - self._unchanged_since, self.cfg))
            bad_range = out_of_range(value, self.cfg)
            found.append(bad_range)
            if bad_range is None:
                found.append(spike(value, self._history, self.cfg))
                # Spikes stay in the history. If the level really moved, the median
                # follows and the flag stops by itself.
                self._history.append(value)
                found.append(self._check_drift(value, now_s))
        return [f for f in found if f is not None]

    def _check_drift(self, value: float, now_s: float) -> FlagDetail | None:
        d = self.cfg.drift
        if d is None or self.warming(now_s):
            return None
        if self._drift_start is None:
            self._drift_start = now_s
        self._recent.append((now_s, value))
        if self._baseline is None:
            if now_s - self._drift_start < d.baseline_s:
                return None
            self._baseline = median(v for _, v in self._recent)
        while self._recent and now_s - self._recent[0][0] > d.recent_s:
            self._recent.popleft()
        return drift_candidate(self._baseline, [v for _, v in self._recent], self.cfg)
