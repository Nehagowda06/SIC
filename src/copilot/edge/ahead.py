"""Auto that plans ahead, for SIMULATED equipment only. The edge process refuses it beside anything real (collector.py).

The tenant's standing yes is the same as for Auto: their own room, the range they saved, and nothing else (DESIGN.md, rule 12). The
planner only says when to run. The thermostat still does the switching, and still holds everything while gas is suspected. When there is
no good plan, or a reading is doubted, or the room has left the range, today's Auto (auto.py) takes over at once.

Learning and planning run in a thread of their own, so they never delay a switch or an alert.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from datetime import datetime

import numpy as np

from copilot.contracts import AheadRules, ControlConfig
from copilot.quality.ahead import Ahead, Past, Plan, Room, learn, plan

log = logging.getLogger("copilot.edge")
NAMES = ("temp", "outdoor", "sun", "heat", "cool", "at")


def refuse(control: ControlConfig, equipment_simulated: bool, sensor_simulated: bool, source) -> None:
    """Planning ahead has never been tried on real equipment, so nobody can switch it on there by mistake."""
    if not (equipment_simulated and sensor_simulated):
        raise ValueError(f"{control.control_id}: planning ahead is for simulated equipment only. Remove `plan_ahead`.")
    if not (hasattr(source, "before") and hasattr(source, "coming")):
        raise ValueError(f"{control.control_id}: planning ahead needs a room with weather and prices, such as the driver `house`")


class Planner(threading.Thread):
    def __init__(self, control: ControlConfig, source, rules: AheadRules, stop: threading.Event, wall: Callable[[], float] = time.time):
        super().__init__(name=f"ahead-{control.control_id}", daemon=True)
        self.control, self._source, self._rules, self._halt, self._wall = control, source, rules, stop, wall
        self._r = rules.model_dump()
        self.step_s = 86400 // rules.steps_a_day
        self._lock = threading.Lock()
        self._range: tuple[float, float] | None = None      # None: Auto is off here, or a person has set this room
        self._temp: float | None = None
        self._ran = {"heat": 0.0, "cool": 0.0}
        self._watched: float | None = None
        self._rows: dict[str, list[float]] | None = None    # what the room did, one row for each step
        self._begun: tuple[float, float | None] | None = None      # the step that runs now: its start, and the temperature then
        self._room: Room | None = None
        self._learned: int | None = None                    # day
        self._searched = 0
        self._made: tuple[float, tuple[float, float]] | None = None
        self._plan: tuple[Plan, float, Ahead, tuple[float, float]] | None = None
        self._goal: float | None = None
        self._news: dict | None = None

    # ------------------------------------------------ called by the thread that switches

    def watch(self, temp: float | None, doing: str | None, allowed: tuple[float, float] | None) -> None:
        """Once a second: what the room and the equipment do, and the range the tenant saved."""
        now = self._wall()
        with self._lock:
            if self._watched is not None and doing in ("heating", "cooling"):
                self._ran["heat" if doing == "heating" else "cool"] += min(5.0, max(0.0, now - self._watched))
            self._watched, self._temp = now, temp
            if allowed != self._range:
                self._range, self._plan, self._goal, self._made = allowed, None, None, None

    def now(self, temp: float) -> tuple[float | None, str] | None:
        """(temperature to aim for, why). None: no plan can be used now, so Auto decides as always."""
        with self._lock:
            if self._plan is None:
                return None
            p, start, ahead, (low, high) = self._plan
            gone = self._wall() - start
            if not 0 <= gone < 1.5 * self.step_s or not low - self._rules.takeover_c <= temp <= high + self._rules.takeover_c:
                return None
            for way, share, sign in (("warms", p.heat[0], 1), ("cools", p.cool[0], -1)):
                if share >= self._rules.least_share and gone < share * self.step_s:
                    if self._goal is None:                   # once for each step, so that it does not run away with the room
                        self._goal = self._aim(temp, float(p.temp[0]), sign, low, high)
                    if (self._goal - temp) * sign > 0:
                        return self._goal, _why(way, p, start, ahead, low, high, self.step_s)
            return None, _rest(p, start, self.step_s, self._rules.least_share)

    def _aim(self, temp: float, planned: float, sign: int, low: float, high: float) -> float:
        c = self.control
        far = max(sign * planned, sign * temp + c.deadband_c + 0.01) * sign           # far enough for the thermostat to start
        steps = (far - c.min_c) / c.step_c
        goal = (math.ceil(steps - 1e-9) if sign > 0 else math.floor(steps + 1e-9)) * c.step_c + c.min_c
        return round(min(goal, high, c.max_c) if sign > 0 else max(goal, low, c.min_c), 2)

    @property
    def planning(self) -> bool:
        with self._lock:
            return self._plan is not None

    def news(self) -> dict | None:
        """The newest plan for the screens, once."""
        with self._lock:
            found, self._news = self._news, None
            return found

    # ------------------------------------------------ its own thread

    def run(self) -> None:
        while not self._halt.wait(1.0):
            try:
                self.work()
            except Exception:                                # a plan is a comfort. Auto goes on without it
                log.exception("%s: no plan", self.control.control_id)
                with self._lock:
                    self._plan = None
                self._halt.wait(60)

    def work(self) -> None:
        now = self._wall()
        start = now - now % self.step_s
        with self._lock:
            temp, allowed = self._temp, self._range
        if self._rows is None:
            self._rows = self._source.before(self._rules.keep_days, self.step_s, start)
        if self._begun is None and temp is None:             # just started, and no reading yet. A real gap later does count
            return
        if self._begun is None or self._begun[0] != start:
            self._turn(start, temp)
        if allowed is None or temp is None or self._begun[1] is None or self._made == (start, allowed):
            return
        with self._lock:
            if allowed != self._range:
                return
            self._made = (start, allowed)
        self._think(start, temp, allowed)

    def _turn(self, start: float, temp: float | None) -> None:
        """A step is over: write down what happened in it."""
        with self._lock:
            ran, self._ran = self._ran, {"heat": 0.0, "cool": 0.0}
            self._goal = None
        if self._begun is not None:
            began, then = self._begun
            missed = round((start - began) / self.step_s) - 1
            if then is None or temp is None or not 0 <= missed <= self._rules.bridge_steps:
                log.info("%s: readings are missing, so it learns the room again", self.control.control_id)
                self._rows, self._room, self._learned = {n: [] for n in NAMES}, None, None
            else:
                for i in range(missed + 1):                  # a short gap is bridged in this memory only, never in the readings
                    at = began + i * self.step_s
                    w = self._source.coming(at, 1, self.step_s)
                    share = {k: min(1.0, v / self.step_s) if i == 0 else 0.0 for k, v in ran.items()}
                    for name, value in zip(NAMES, (then + (temp - then) * i / (missed + 1), w["outdoor"][0], w["sun"][0], share["heat"], share["cool"], at)):
                        self._rows[name].append(value)
                keep = self._rules.keep_days * self._rules.steps_a_day
                self._rows = {n: v[-keep:] for n, v in self._rows.items()}
        self._begun = (start, temp)

    def _past(self, extra: dict[str, float] | None = None) -> Past:
        rows = {n: np.array([*v, *([extra[n]] if extra else [])]) for n, v in self._rows.items()}
        return Past(*(rows[n] for n in NAMES[:5]), self._of_day(rows["at"]))

    def _of_day(self, at) -> np.ndarray:
        t = [datetime.fromtimestamp(x) for x in at]
        return np.array([(x.hour * 3600 + x.minute * 60) // self.step_s for x in t], int)

    def _think(self, start: float, temp: float, allowed: tuple[float, float]) -> None:
        day = int(start // 86400)
        if self._learned != day:
            again = self._searched % self._rules.search_again_days
            self._room = learn(self._past(), self._r, self._room if again else None)
            self._learned, self._searched = day, self._searched + 1
        room, n, made = self._room, self._rules.ahead_steps, None
        if room is not None and room.error_c <= self._rules.most_error_c:
            w = self._source.coming(start, n, self.step_s)
            price = np.array(w["price"])
            inside = min(self._rules.inside_c, (allowed[1] - allowed[0]) / 4)
            ahead = Ahead(np.array(w["outdoor"]), np.array(w["sun"]), np.full(n, allowed[0] + inside), np.full(n, allowed[1] - inside), price, price,
                          self._of_day([start + k * self.step_s for k in range(n)]))
            now = {"temp": temp, "outdoor": ahead.outdoor[0], "sun": ahead.sun[0], "heat": 0.0, "cool": 0.0, "at": start}
            p = plan(room, self._past(now), ahead, self._source.kw, self._source.kw, self._r)
            if p.solved:
                made = (p, start, ahead, allowed)
        with self._lock:
            if allowed != self._range:                       # changed while it was thinking
                return
            self._plan = made
            self._news = None if made is None else {
                "start": datetime.fromtimestamp(start).astimezone().isoformat(timespec="seconds"), "step_s": self.step_s, "low": allowed[0], "high": allowed[1],
                "now": round(temp, 2), "temp": [round(float(x), 2) for x in p.temp], "idle": [round(float(x), 2) for x in p.idle_temp],
                "heat": [round(float(x), 2) for x in p.heat], "cool": [round(float(x), 2) for x in p.cool], "price": [round(float(x), 3) for x in price],
                "cost": round(p.cost, 2), "error_c": round(room.error_c, 2), "days": round(len(self._rows["at"]) / self._rules.steps_a_day, 1)}


def _clock(at: float) -> str:
    return datetime.fromtimestamp(at).strftime("%H:%M")


def _why(way: str, p: Plan, start: float, ahead: Ahead, low: float, high: float, step_s: int) -> str:
    outside = np.flatnonzero(p.idle_temp < low if way == "warms" else p.idle_temp > high)
    price = ahead.heat_price
    dear = np.flatnonzero(price > 1.05 * price[0])
    if len(outside) and len(dear) and 0 < dear[0] <= outside[0]:
        return f"Auto planned ahead: it {way} the room now, because electricity costs more from {_clock(start + dear[0] * step_s)}."
    if len(outside) and outside[0] > 0:
        return f"Auto planned ahead: without it, the room would leave your range at about {_clock(start + (outside[0] + 1) * step_s)}."
    return f"Auto planned ahead: it {way} the room a little, to stay in your range."


def _rest(p: Plan, start: float, step_s: int, least: float) -> str:
    runs = np.flatnonzero(np.maximum(p.heat, p.cool)[1:] >= least)
    return f"Auto planned ahead: off until about {_clock(start + (runs[0] + 1) * step_s)}." if len(runs) else "Auto planned ahead: nothing is needed in the next hours."
