"""Things that can warm or cool a room. Only the edge process may load this package.

A driver is one module here with a class `Driver`:

    class Driver:
        def __init__(self, config: ControlConfig): ...
        def apply(self, doing: str, target_c: float | None) -> None: ...   "cool", "heat" or "off"
        def close(self) -> None: ...

`apply` may raise. The edge process then says the equipment did not answer, and tries again.
Import hardware libraries inside the methods, never at module level.
"""

from __future__ import annotations

from importlib import import_module

from copilot.contracts import ControlConfig


def create(config: ControlConfig):
    try:
        module = import_module(f"copilot.controls.{config.driver}")
    except ModuleNotFoundError as e:
        if e.name != f"copilot.controls.{config.driver}":
            raise
        raise ValueError(f"{config.control_id}: there is no control driver called {config.driver!r}. "
                         f"Add src/copilot/controls/{config.driver}.py.") from None
    return module.Driver(config)
