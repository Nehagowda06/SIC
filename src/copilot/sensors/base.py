"""The one interface every sensor implements.

To add a sensor protocol, create `drivers/<name>.py` with a class called `Driver`
and set `driver: <name>` in the inventory. Nothing else needs to change.

A driver only reads and decodes. It does not timestamp, flag, smooth, retry or
store. Import hardware libraries inside `open()`, so the package still loads on a
laptop.
"""

from __future__ import annotations

from typing import ClassVar, Protocol, runtime_checkable

from copilot.contracts import DeviceConfig, Origin, RawReading


@runtime_checkable
class SensorDriver(Protocol):
    def open(self) -> None: ...
    def read(self) -> list[RawReading]: ...
    def close(self) -> None: ...


class BaseDriver:
    """Optional convenience base class."""

    origin: ClassVar[Origin] = Origin.LIVE

    def __init__(self, config: DeviceConfig):
        self.config = config

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass
