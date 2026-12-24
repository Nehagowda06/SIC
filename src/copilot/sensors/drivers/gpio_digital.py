"""Any module with an on/off output pin: MQ boards (DO), PIR, sound threshold boards.

bus: {type: gpio, pin: 17}
options: {active_high: true, pull_up: null}

Reads 1 when the module is signalling, 0 otherwise. Give the channel
`state_labels` so people see words, not digits.

WIRING: a module powered from 5 V may put 5 V on this pin. The Pi accepts 3.3 V
at most, so use a voltage divider.
"""

from __future__ import annotations

from copilot.contracts import DeviceConfig, RawReading

from ..base import BaseDriver


def decode(level: int, active_high: bool) -> int:
    return int(bool(level) == active_high)


class Driver(BaseDriver):
    def __init__(self, config: DeviceConfig):
        super().__init__(config)
        if len(config.channels) != 1:
            raise ValueError(f"{config.device_id}: gpio_digital has exactly one channel")
        self._pin = config.bus["pin"]
        self._active_high = bool(config.options.get("active_high", True))
        self._pull_up = config.options.get("pull_up")
        self._device = None

    def open(self) -> None:
        from gpiozero import InputDevice

        # With no pull resistor gpiozero must be told the polarity. We always ask
        # for the electrical level and apply the polarity ourselves in decode().
        if self._pull_up is None:
            self._device = InputDevice(self._pin, pull_up=None, active_state=True)
        else:
            self._device = InputDevice(self._pin, pull_up=self._pull_up)

    def read(self) -> list[RawReading]:
        level = int(self._device.pin.state)
        return [RawReading(
            channel_id=self.config.channels[0].channel_id,
            value=decode(level, self._active_high), raw=level)]

    def close(self) -> None:
        if self._device is not None:
            self._device.close()
            self._device = None
