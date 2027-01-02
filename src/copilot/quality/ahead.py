"""Planning ahead: when to heat or cool, so that a room stays in its range for less money. Pure, no I/O.

1. `learn` fits a small model of one room to its own past: how fast it loses warmth, what the sun and the equipment do, and
   how much warmth its walls and floor hold. Nothing about the building has to be typed in.
2. `plan` looks at the forecast of the weather and the price for the next hours, and finds the cheapest use of the equipment
   that keeps the room between two limits. This is what engineers call model predictive control.

Every step is arithmetic that can be read. No language model takes part. It knows nothing about gas, people or switches:
the edge process decides if a plan may be used at all (edge/ahead.py). Numbers stand in config/ahead.yaml.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class Past:
    """One row for each step: values at its start, and what the equipment did during it (share of full power, 0 to 1)."""

    temp: np.ndarray
    outdoor: np.ndarray
    sun: np.ndarray                 # W/m² on flat ground
    heat: np.ndarray
    cool: np.ndarray
    step_of_day: np.ndarray         # 0 is midnight

    def __len__(self) -> int:
        return len(self.temp)


@dataclass(frozen=True)
class Ahead:
    """What is expected for each step to come. Prices are for one kWh."""

    outdoor: np.ndarray
    sun: np.ndarray
    low: np.ndarray                 # limits at the END of each step
    high: np.ndarray
    heat_price: np.ndarray
    cool_price: np.ndarray
    step_of_day: np.ndarray


@dataclass(frozen=True)
class Room:
    """What was learned. `w`: effect in °C for each step. `error_c`: usual error of a forecast of `judged` steps."""

    w: np.ndarray
    slow: int                       # steps in which walls and furniture follow the air
    lag: int                        # steps in which the equipment's warmth arrives (1: at once)
    daily: np.ndarray               # what happens every day at the same time, such as people and computers
    error_c: float
    still_c: float                  # error of saying "it stays as it is"
    heats: bool
    cools: bool


@dataclass(frozen=True)
class Plan:
    heat: np.ndarray
    cool: np.ndarray
    temp: np.ndarray                # expected at the end of each step
    cost: float
    idle_temp: np.ndarray           # expected if the equipment does nothing
    solved: bool


WALL_END = 1e-5
NAMES = ("outdoor", "walls", "sun", "heat", "heat in cold air", "cool", "always", "sun on walls", "outdoor on walls")


def _follow(x: np.ndarray, steps: int, start: float) -> np.ndarray:
    """A value that follows `x` slowly: before each step."""
    out, v = np.empty(len(x)), start
    for i, now in enumerate(x):
        out[i] = v
        v += (now - v) / steps
    return out


def _arrive(u: np.ndarray, lag: int) -> np.ndarray:
    """What of the equipment's warmth reaches the room in each step."""
    return u if lag <= 1 else _follow(u, lag, u[:lag].mean() if len(u) else 0.0) * (1 - 1 / lag) + u / lag


def _walls(w, slow: int, past: Past) -> np.ndarray:
    """How warm walls and floor were at each step. Nobody measures that, so it is worked out from what the air, sun and weather did."""
    out, m = np.empty(len(past)), past.temp[:slow].mean()
    warm = w[7] * past.sun / 1000
    for i, (t, o, add) in enumerate(zip(past.temp.tolist(), past.outdoor.tolist(), warm.tolist())):
        out[i] = m
        m += (t - m) / slow + w[8] * (o - m) / 1000 + add
    return out


def _strength(w, outdoor: np.ndarray) -> np.ndarray:
    """What heating at full power does, which changes with the weather. Never below 0: carried on to a day that is warmer than any it
    learned from, the line said that heating cools, and a house that was already too warm was heated (found after the sealed test)."""
    return np.maximum(0.0, w[3] + w[4] * (outdoor - 7) / 10)


def _roll(w, slow, lag, past: Past, starts: np.ndarray, steps: int, daily: np.ndarray) -> np.ndarray:
    """Temperatures 1..steps after each start, from the model alone. One row for each start."""
    given = w[2] * past.sun / 1000 + _arrive(past.heat * _strength(w, past.outdoor), lag) + w[5] * _arrive(past.cool, lag) + w[6] + daily[past.step_of_day]
    warm = w[7] * past.sun / 1000
    t, m, out = past.temp[starts].copy(), _walls(w, slow, past)[starts], np.empty((len(starts), steps))
    for k in range(steps):
        i = starts + k
        o = past.outdoor[i]
        t, m = t + w[0] * (o - t) / 10 + w[1] * (m - t) + given[i], m + (t - m) / slow + w[8] * (o - m) / 1000 + warm[i]
        out[:, k] = t
    return out


def _habits(w, slow, lag, past: Past, daily: np.ndarray, rules: dict) -> np.ndarray:
    """What the model still misses at the same time every day."""
    one = past.temp[1:] - _roll(w, slow, lag, past, np.arange(len(past) - 1), 1, daily)[:, 0]
    of, a_day = past.step_of_day[:-1], rules["steps_a_day"]
    seen = len(past) / a_day
    return daily + np.array([one[of == s].mean() if (of == s).any() else 0.0 for s in range(a_day)]) * seen / (seen + rules["daily_doubt"])


def learn(past: Past, rules: dict, like: Room | None = None) -> Room | None:
    """None when there is too little to learn from, or when the equipment never ran. `like`: begin from what was learned before."""
    a_day, ahead = rules["steps_a_day"], rules["judged"]
    good = np.isfinite(past.temp) & np.isfinite(past.outdoor) & np.isfinite(past.sun)
    if len(past) < rules["learn_days"] * a_day or not good.all():
        return None
    heats, cools = past.heat.sum() >= rules["least_steps_run"], past.cool.sum() >= rules["least_steps_run"]
    if not (heats or cools):
        return None
    use = np.ones(len(NAMES), bool)
    use[3], use[4], use[5] = heats, heats and np.ptp(past.outdoor[past.heat > 0.02]) > 5, cools
    least = np.array([0, 0, 0, 0, -np.inf, -np.inf, -np.inf, 0, 0])
    most = np.array([2, 0.9, np.inf, np.inf, np.inf, 0, np.inf, np.inf, 100])
    starts = np.arange(0, len(past) - ahead, rules["start_every"])
    y = np.stack([past.temp[starts + k + 1] for k in range(ahead)], axis=1)
    best = None
    first = np.array([0.05, 0.1, 0.1, 1.0, 0.0, -1.0, 0.0, 0.1, 1.0])
    known = like is not None and like.heats == heats and like.cools == cools
    for slow in [like.slow] if known else rules["slow_steps"]:
        for lag in [like.lag] if known else rules["lag_steps"]:
            w, daily, score = (like.w * use, like.daily, np.inf) if known else (np.where(use, first, 0.0), np.zeros(a_day), np.inf)
            for _ in range(rules["habit_rounds"]):
                w, now = _fit(w, slow, lag, past, starts, y, daily, use, least, most, rules)
                if best is None or now < best[0]:
                    best = (now, w, slow, lag, daily)
                if now > score * 0.99:
                    break
                score, daily = now, _habits(w, slow, lag, past, daily, rules)
    score, w, slow, lag, daily = best
    still = float(np.sqrt(np.mean((past.temp[starts][:, None] - y) ** 2)))
    return Room(w, slow, lag, daily, score, still, bool(heats), bool(cools))


def _fit(w, slow, lag, past, starts, y, daily, use, least, most, rules) -> tuple[np.ndarray, float]:
    """Least squares on forecasts of a whole day, not of one step: a plan needs the whole day (Levenberg and Marquardt's method)."""
    def miss(w):
        return (_roll(w, slow, lag, past, starts, y.shape[1], daily) - y)[:, ::2].ravel()
    r, damp, same = miss(w), 1.0, np.eye(len(w))
    for _ in range(rules["fit_rounds"]):
        j = np.stack([(miss(w + 1e-4 * same[i]) - r) / 1e-4 if use[i] else 0 * r for i in range(len(w))], axis=1)
        a = j.T @ j
        new = np.clip(w - np.linalg.solve(a + np.diag(damp * np.diag(a) + 1e-6), j.T @ r), least, most)
        rn = miss(new)
        if np.isfinite(rn).all() and rn @ rn < r @ r:
            done = r @ r - rn @ rn < 1e-3 * (r @ r)
            w, r, damp = new, rn, damp / 5
            if done:
                break
        else:
            damp *= 5
            if damp > 1e6:
                break
    return w, float(np.sqrt(np.mean(r * r)))


def _expect(room: Room, past: Past, ahead: Ahead, rules: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(temperatures if nothing runs, effect of heating in each step on each later temperature, the same for cooling)"""
    n, w = len(ahead.outdoor), room.w
    back = np.arange(max(0, len(past) - 1 - rules["correct_steps"]), len(past) - 1)
    wrong = past.temp[back + 1] - _roll(w, room.slow, room.lag, past, back, 1, room.daily)[:, 0] if len(back) else np.zeros(1)
    offset = float(np.median(wrong))                  # the model is a little off today, and will be for a while
    given = (w[2] * ahead.sun / 1000 + w[6] + room.daily[ahead.step_of_day] + w[0] * ahead.outdoor / 10
             + offset * np.exp(-np.arange(n) / rules["correct_fades"]))
    warm = w[7] * ahead.sun / 1000 + w[8] * ahead.outdoor / 1000
    runs = (_strength(w, ahead.outdoor), np.full(n, w[5]))

    def go(t, m, held, add, world: bool):            # held: warmth still on its way. world: with weather and habits, or the equipment alone
        out = np.empty((len(add), n))
        for k in range(n):
            held = held + (add[:, k] - held) / room.lag
            t, m = (t * (1 - w[0] / 10 - w[1]) + w[1] * m + given[k] * world + held,
                    m + (t - m) / room.slow - w[8] * m / 1000 + warm[k] * world)
            out[:, k] = t
        return out

    before = (past.heat * _strength(w, past.outdoor) + past.cool * w[5])[:-1]      # the last row has not run yet
    still_coming = _follow(np.append(before, 0.0), room.lag, before[:room.lag].mean() if len(before) else 0.0)[-1] if room.lag > 1 else 0.0
    idle = go(past.temp[-1:], _walls(w, room.slow, past)[-1:], np.array([still_coming]), np.zeros((1, n)), True)[0]
    zero = np.zeros(n)
    by_heat, by_cool = (go(zero, zero, zero, np.diag(r), False).T for r in runs)
    return idle, by_heat, by_cool


def _cheapest(price, even, hard, idle, g, low, high) -> tuple[np.ndarray, bool]:
    """Least of price·u + even·u²/2 + hard·(degrees outside)²/2, with each u between 0 and 1.

    An interior point method: a wall at 0 and 1 that gets thinner each round. What is left at the end is at most `WALL_END` for
    each wall away from the best there is, so "solved" is a proof and not a guess.
    """
    u, wall, solved = np.full(len(price), 0.1), 1.0, False

    def value(u):
        t = idle + g @ u
        return (price @ u + (even * u) @ u / 2 + hard / 2 * (np.sum(np.maximum(0, low - t) ** 2) + np.sum(np.maximum(0, t - high) ** 2))
                - wall * (np.log(u).sum() + np.log(1 - u).sum()))

    while True:
        now, solved = value(u), False
        for _ in range(50):
            t = idle + g @ u
            under, over = np.maximum(0, low - t), np.maximum(0, t - high)
            slope = price + even * u + hard * (g.T @ (over - under)) - wall / u + wall / (1 - u)
            out = g[(under > 0) | (over > 0)]
            move = -np.linalg.solve(np.diag(even + wall / u ** 2 + wall / (1 - u) ** 2) + hard * out.T @ out, slope)
            gain = -slope @ move
            if gain < wall * 1e-2:
                solved = True
                break
            with np.errstate(divide="ignore"):
                part = min(1.0, 0.99 * np.min(np.where(move < 0, -u / move, np.where(move > 0, (1 - u) / move, np.inf))))
            while part > 1e-10 and value(u + part * move) > now - 1e-4 * part * gain:
                part /= 2
            if part <= 1e-10:
                break
            u = u + part * move
            now = value(u)
        if wall <= WALL_END:
            return np.where(u < 1e-3, 0.0, u), solved
        wall /= 6


def plan(room: Room, past: Past, ahead: Ahead, heat_kw: float, cool_kw: float, rules: dict) -> Plan:
    """The cheapest use of the equipment. `past` ends with a row for now, whose heat and cool are not known yet (0).

    Going over a limit costs much more than any energy, and more for each degree: so a room that cannot be kept in time is
    brought there as well as possible. A small cost for hard running spreads the work and keeps peaks low.
    """
    n, hours = len(ahead.outdoor), 24 / rules["steps_a_day"]
    idle, by_heat, by_cool = _expect(room, past, ahead, rules)
    g = np.hstack([by_heat, by_cool])
    price = np.concatenate([ahead.heat_price * heat_kw, ahead.cool_price * cool_kw]) * hours
    each = np.repeat([np.abs(price[:n]).mean() * room.heats, np.abs(price[n:]).mean() * room.cools], n)
    usual = max(1e-9, float(each.max()))
    price, each = price / usual, each / usual        # so that the weights mean the same in every currency
    use = np.repeat([room.heats, room.cools], n)
    gap = np.minimum(rules["margin_c"], (ahead.high - ahead.low) / 2 - 0.05)
    u = np.zeros(2 * n)
    u[use], solved = _cheapest(price[use], rules["even"] * each[use] + 1e-6, rules["hard"], idle, g[:, use], ahead.low + gap, ahead.high - gap)
    if past.temp[-1] > ahead.high[0]:                # whatever was learned: never heat a room that is too warm, or cool one that is too cold
        u[0] = 0.0
    if past.temp[-1] < ahead.low[0]:
        u[n] = 0.0
    return Plan(u[:n], u[n:], idle + g @ u, float(price @ u * usual), idle, solved)
