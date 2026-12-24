"""The safety path. Deterministic, in memory, and independent of everything else.

It sees every raw reading. Quality flags are deliberately not an input: a real
gas release looks like a spike or an out-of-range value, so a filter placed in
front of this code could hide it. Warm-up is the one exception, because a cold
sensor reads as if gas were present. During warm-up we say that gas monitoring
is unavailable.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from copilot.contracts import AlertKind, ChannelConfig
from copilot.policy.hazard import gas_steps

GAS: AlertKind = "GAS_RESPONSE_ELEVATED"
UNAVAILABLE: AlertKind = "GAS_MONITORING_UNAVAILABLE"

WINDOW = 5        # look at this many readings
NEEDED = 3        # and alert when this many are past the threshold
QUIET_S = 60.0    # readings must stay quiet this long before the buzzer stops


def hazard_text(zone_label: str, emergency_number: str) -> str:
    return (
        f"{zone_label}: gas or smoke sensor response is elevated. Gas type unknown. "
        f"{gas_steps(emergency_number)}"
    )


def unavailable_text(zone_label: str) -> str:
    return (
        f"{zone_label}: gas monitoring is unavailable. "
        "The system cannot tell you about gas or smoke there."
    )


@dataclass(eq=False)
class Sample:
    mono_ns: int
    value: float | None
    observation_id: int | None = None   # known only after the row is stored


@dataclass
class Change:
    kind: AlertKind
    action: str                         # "raise" or "end"
    reason: str = ""
    onset_mono_ns: int | None = None
    samples: list[Sample] = field(default_factory=list)


class HazardMonitor:
    """Watches one hazard channel."""

    def __init__(self, cfg: ChannelConfig):
        self.cfg = cfg
        self.gas_active = False
        self.unavailable_reason: str | None = None
        self._window: deque[Sample] = deque(maxlen=WINDOW)
        self._last_ok_ns: int | None = None
        self._quiet_since_ns: int | None = None

    def on_reading(self, value: float | None, mono_ns: int, warming: bool = False) -> tuple[Sample, list[Change]]:
        sample = Sample(mono_ns, value)
        changes: list[Change] = []
        if value is not None:
            gap_ns = mono_ns - (self._last_ok_ns if self._last_ok_ns is not None else mono_ns)
            if gap_ns > self.cfg.stale_after_s * 1e9:
                self._quiet_since_ns = None   # silence is not the same as quiet readings
            self._last_ok_ns = mono_ns
        if not warming:
            self._window.append(sample)
            changes += self._evaluate(sample)
        return sample, changes + self.on_tick(mono_ns, warming)

    def _evaluate(self, sample: Sample) -> list[Change]:
        alarm = self.cfg.alarm
        past = [s for s in self._window if s.value is not None and alarm.past_trigger(s.value)]
        if len(past) >= NEEDED:
            self._quiet_since_ns = None
            if not self.gas_active:
                self.gas_active = True
                return [Change(GAS, "raise", f"{len(past)} of the last {len(self._window)} readings past the threshold",
                               onset_mono_ns=past[0].mono_ns, samples=past)]
            return []
        if self.gas_active and sample.value is not None:
            if not alarm.past_clear(sample.value):
                self._quiet_since_ns = None
            elif self._quiet_since_ns is None:
                self._quiet_since_ns = sample.mono_ns
            elif sample.mono_ns - self._quiet_since_ns >= QUIET_S * 1e9:
                self.gas_active = False
                self._quiet_since_ns = None
                return [Change(GAS, "end", f"readings quiet for {QUIET_S:.0f} s")]
        return []

    def on_tick(self, now_ns: int, warming: bool = False) -> list[Change]:
        """Call often, even when no readings arrive. Unavailable until proven otherwise."""
        if warming:
            reason = "the sensor is warming up"
        elif self._last_ok_ns is None:
            reason = "the sensor has not given a reading yet"
        elif now_ns - self._last_ok_ns > self.cfg.stale_after_s * 1e9:
            reason = "the sensor has stopped giving readings"
        else:
            reason = None
        if reason == self.unavailable_reason:
            return []
        changes = []
        if self.unavailable_reason is not None:
            changes.append(Change(UNAVAILABLE, "end"))
        if reason is not None:
            changes.append(Change(UNAVAILABLE, "raise", reason))
        self.unavailable_reason = reason
        return changes
