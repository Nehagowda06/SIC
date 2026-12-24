"""Find a driver by the name used in the inventory."""

from __future__ import annotations

import importlib

from copilot.contracts import DeviceConfig, Origin

from .base import SensorDriver

_BUILT_IN = {"sim", "replay"}


def driver_class(name: str) -> type:
    module = f"copilot.sensors.{name}" if name in _BUILT_IN else f"copilot.sensors.drivers.{name}"
    try:
        found = importlib.import_module(module)
    except ModuleNotFoundError as e:
        if e.name != module:
            raise  # the driver exists but something it imports is missing
        raise LookupError(f"no driver called {name!r}: expected a file sensors/drivers/{name}.py") from None
    try:
        return found.Driver
    except AttributeError:
        raise LookupError(f"{module} must define a class called Driver") from None


def origin_of(name: str) -> Origin:
    return getattr(driver_class(name), "origin", Origin.LIVE)


def create(config: DeviceConfig) -> SensorDriver:
    driver = driver_class(config.driver)(config)
    if not isinstance(driver, SensorDriver):
        raise TypeError(f"{config.driver}: Driver needs open(), read() and close()")
    return driver
