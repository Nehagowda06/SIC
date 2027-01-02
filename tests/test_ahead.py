"""Planning ahead: learning a room, and the cheapest way to keep it in its range."""

from dataclasses import replace

import numpy as np
import pytest
import yaml

from copilot.quality.ahead import Ahead, Past, learn, plan

RULES = yaml.safe_load(open("config/ahead.yaml", encoding="utf-8"))
DAY = RULES["steps_a_day"]


def weather(days: int, cold: float = 5.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    of = np.arange(days * DAY) % DAY
    slow = 2 * np.sin(np.arange(days * DAY) / 90)
    return cold + slow + 4 * np.sin(2 * np.pi * (of - 18) / DAY), 500 * np.maximum(0, np.sin(np.pi * (of - 14) / 20)) * (of > 14) * (of < 34), of


def live(temp: float, walls: float, outdoor: float, sun: float, heat: float, cool: float = 0.0) -> tuple[float, float]:
    """A room that the planner does not know: its air, its walls, and a heater that warms it by 2 °C in each step."""
    return (temp + 0.04 * (outdoor - temp) + 0.25 * (walls - temp) + 0.8 * sun / 1000 + 2.0 * heat - 2.0 * cool,
            walls + (temp - walls) / 30 + 0.3 * sun / 1000)


@pytest.fixture(scope="module")
def lived() -> tuple[Past, float]:
    """Two weeks with an ordinary thermostat: on below 20 °C, off above 21.5 °C."""
    outdoor, sun, of = weather(14)
    t, m, on, rows = 20.0, 19.0, False, []
    for o, s in zip(outdoor, sun):
        on = t < 20 or (on and t < 21.5)
        rows.append((t, float(on)))
        t, m = live(t, m, o, s, float(on))
    temp, heat = np.array(rows).T
    return Past(temp, outdoor, sun, heat, np.zeros(len(temp)), of), m


@pytest.fixture(scope="module")
def room(lived):
    return learn(lived[0], RULES)


def coming(outdoor, sun, of, price, low=20.0, high=23.0) -> Ahead:
    n = len(outdoor)
    return Ahead(outdoor, sun, np.full(n, low), np.full(n, high), price, price, of)


def test_it_foretells_a_day_far_better_than_saying_nothing_changes(room):
    assert room.heats and not room.cools
    assert room.error_c < 0.3 and room.error_c < room.still_c / 3


def test_too_little_or_broken_past_teaches_nothing(lived):
    p = lived[0]
    few = Past(*(getattr(p, n)[:DAY * 3] for n in ("temp", "outdoor", "sun", "heat", "cool", "step_of_day")))
    assert learn(few, RULES) is None
    assert learn(Past(p.temp, p.outdoor, p.sun, 0 * p.heat, p.cool, p.step_of_day), RULES) is None          # it never ran
    hole = p.temp.copy()
    hole[100] = np.nan
    assert learn(Past(hole, p.outdoor, p.sun, p.heat, p.cool, p.step_of_day), RULES) is None


def drive(room, lived, days: int, price, planned: bool) -> tuple[float, float, np.ndarray]:
    """(cost, degrees outside of 20 to 23 °C added up, share of each step that it ran)"""
    past, m = lived
    outdoor, sun, of = weather(days + 2, cold=3)
    t, on, cost, outside, ran = float(past.temp[-1]), False, 0.0, 0.0, []
    for k in range(days * DAY):
        if planned:
            now = Past(*(np.append(getattr(past, n), v) for n, v in (("temp", t), ("outdoor", outdoor[k]), ("sun", sun[k]), ("heat", 0.0), ("cool", 0.0), ("step_of_day", of[k]))))
            ahead = slice(k, k + RULES["ahead_steps"])
            p = plan(room, now, coming(outdoor[ahead], sun[ahead], of[ahead], price[of[ahead]]), 1.0, 0.0, RULES)
            assert p.solved and (p.heat >= 0).all() and (p.heat <= 1).all() and (p.cool == 0).all()
            share = float(p.heat[0])
        else:
            on = t < 20 or (on and t < 21.5)
            share = float(on)
        past = Past(*(np.append(getattr(past, n), v) for n, v in (("temp", t), ("outdoor", outdoor[k]), ("sun", sun[k]), ("heat", share), ("cool", 0.0), ("step_of_day", of[k]))))
        t, m = live(t, m, outdoor[k], sun[k], share)
        cost += price[of[k]] * share
        outside += max(0, 20 - t) + max(0, t - 23)
        ran.append(share)
    return cost, outside, np.array(ran)


def test_it_costs_less_than_a_thermostat_and_stays_in_the_range(room, lived):
    price = np.where((np.arange(DAY) >= 8) & (np.arange(DAY) < 16), 3.0, 1.0)       # dear from 4:00 to 8:00
    cost, outside, ran = drive(room, lived, 4, price, planned=True)
    usual, outside_usual, ran_usual = drive(room, lived, 4, price, planned=False)
    assert cost < 0.9 * usual
    assert outside <= outside_usual
    of = np.arange(len(ran)) % DAY
    dear = (of >= 8) & (of < 16)
    assert ran[dear].mean() < ran_usual[dear].mean()                                  # it warms up before


def test_nothing_runs_when_nothing_is_needed(room, lived):
    past = lived[0]
    warm = np.full(48, 21.0)
    p = plan(room, past, coming(warm, 0 * warm, past.step_of_day[:48], np.ones(48), low=10, high=35), 1.0, 1.0, RULES)
    assert p.heat.max() < 0.01 and p.cool.max() == 0


@pytest.mark.parametrize("price", [-1.0, 0.0])
def test_free_or_negative_prices_do_not_break_it(room, lived, price):
    past = lived[0]
    cold = np.full(48, 0.0)
    p = plan(room, past, coming(cold, cold, past.step_of_day[:48], np.full(48, price)), 1.0, 1.0, RULES)
    assert p.solved and np.isfinite(p.temp).all() and p.temp.max() < 24


def test_a_room_that_cannot_be_kept_still_gets_an_answer(room, lived):
    past = lived[0]
    freezing = np.full(48, -40.0)
    p = plan(room, past, coming(freezing, 0 * freezing, past.step_of_day[:48], np.ones(48)), 1.0, 1.0, RULES)
    assert p.solved and p.heat.min() > 0.9


def test_heating_is_never_thought_to_cool_on_a_warm_day(room, lived):
    """Found in the sealed test: learned in winter, carried on to a warm spring day, and a house at 31 °C was heated."""
    w = room.w.copy()
    w[4] = -2 * w[3]                                          # on paper, heating then cools from 12 °C outdoors
    odd, (past, _) = replace(room, w=w), lived
    hot = Past(*(np.append(getattr(past, n), x) for n, x in (("temp", 26.0), ("outdoor", 23.0), ("sun", 700.0), ("heat", 0), ("cool", 0), ("step_of_day", 0))))
    p = plan(odd, hot, coming(np.full(DAY, 23.0), np.full(DAY, 700.0), np.arange(DAY), np.full(DAY, 0.3)), 1.0, 0.0, RULES)
    assert p.solved and p.heat.max() < 0.02


def test_a_room_that_is_too_warm_now_is_not_heated_now_whatever_comes(room, lived):
    past, _ = lived
    hot = Past(*(np.append(getattr(past, n), x) for n, x in (("temp", 23.5), ("outdoor", -25.0), ("sun", 0.0), ("heat", 0), ("cool", 0), ("step_of_day", 0))))
    p = plan(room, hot, coming(np.full(DAY, -25.0), np.zeros(DAY), np.arange(DAY), np.linspace(0.01, 5, DAY)), 1.0, 0.0, RULES)
    assert p.heat[0] == 0 and p.heat.max() > 0.5
