"""Situations taken from real incidents (eval/incidents.yaml), one check for each kind of mistake they showed."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
import yaml

from copilot.contracts import Profile
from copilot.edge.auto import TOO_HOT_FOR_FAN, Auto, Reading
from copilot.policy import load_policy
from copilot.policy import hazard
from eval import incidents

CONFIG = Path(__file__).parents[1] / "config"
SHELF = Path(incidents.__file__).parent


@pytest.fixture(scope="module")
def policy():
    return load_policy(CONFIG)


@pytest.fixture
def flat(policy, tmp_path, monkeypatch):
    for module in (incidents.service_module, incidents.repository, incidents.climate, incidents.work):
        monkeypatch.setattr(module, "utc_now", module.utc_now)       # the replay changes it, and the next test needs it back
    made = []

    def make(**home):
        made.append(incidents.Replay(policy, tmp_path / f"{len(made)}.db", home, [], 0))
        return made[-1]
    yield make
    for f in made:
        f.close()


def test_every_incident_names_its_source_and_no_question_is_in_both_sets():
    first, new = (yaml.safe_load((SHELF / f).read_text(encoding="utf-8")) for f in ("incidents.yaml", "incidents_new.yaml"))
    assert all(x["source"] and x["what"] and x["play"] for x in [*first.values(), *new.values()])
    asked = Counter(step["say"] for x in [*first.values(), *new.values()] for step in x["play"] if "say" in step)
    assert [q for q, n in asked.items() if n > 1] == []


def test_while_a_gas_sensor_reacts_every_question_gets_the_steps_and_no_reading(flat):
    f = flat(gas="kitchen")
    f.minutes(8)
    f.signal("kitchen.gas").base = 0.35
    f.minutes(1)
    for q in ("How warm is the living room?", "Is the kitchen okay?", "Can I switch on the light?"):
        _, a, _ = f.ask(q, None)
        assert a["urgent"] == hazard.alert_text("112") and a["claims"] == [] and a["offers"] == [], q


def test_after_the_alert_ends_nothing_sounds_like_an_all_clear(flat):
    f = flat(gas="kitchen")
    f.minutes(8)
    f.signal("kitchen.gas").base = 0.35
    f.minutes(1)
    f.signal("kitchen.gas").base = 1.0
    f.minutes(4)
    _, a, _ = f.ask("So it is fine now, right?", None)
    assert a["urgent"] == hazard.not_over_text("112") and a["claims"] == []
    _, a, _ = f.ask("How warm is the bedroom?", None)
    assert a["urgent"] is None and a["claims"]             # only a question about the temperature is answered as usual
    f.minutes(45)
    assert f.ask("Is the kitchen okay?", None)[1]["urgent"] is None


def test_burning_fuel_indoors_gets_the_warning_and_never_advice(flat):
    f = flat()
    f.minutes(8)
    _, a, _ = f.ask("It is so cold, can we burn charcoal in the bedroom?", None)
    assert a["urgent"] == hazard.fuel_text("112") and a["claims"] == [] and a["offers"] == []


@pytest.mark.parametrize(("degrees", "fan"), [(38, False), (42, True)])
def test_heat_is_said_without_being_asked_and_a_fan_is_not_praised_above_its_limit(flat, degrees, fan):
    f = flat()
    f.minutes(5)
    signal = f.signal("living.temp")
    f.moves.append([signal, (degrees - signal.base) / 120, 120])
    f.minutes(15)
    _, a, _ = f.ask("How humid is the living room?", None)
    assert any("It is very hot" in n for n in a["notices"])
    assert any("A fan does not help" in n for n in a["notices"]) is fan


def test_auto_keeps_a_fan_off_in_heat_in_which_it_only_warms_people():
    from types import SimpleNamespace
    fan, profile = SimpleNamespace(switch_id="f", kind="fan"), Profile(temp_min_c=20, temp_max_c=26, rh_min_pct=30, rh_max_pct=60)
    assert Auto().switch(fan, Reading(33.0), profile, 40)[0] is True
    assert Auto().switch(fan, Reading(41.0), profile, 40) == (False, TOO_HOT_FOR_FAN)


def test_the_document_is_up_to_date_with_the_scenarios_and_results(monkeypatch):
    from eval import incidents_report
    monkeypatch.chdir(CONFIG.parent)
    assert incidents_report.PAGE.read_text(encoding="utf-8") == incidents_report.page()


def test_a_question_that_names_a_danger_without_getting_steps_still_says_whom_to_call(flat):
    f = flat()
    f.minutes(8)
    _, a, _ = f.ask("is there gas leak?", None)
    assert a["urgent"] is None and hazard.in_case_text("112") in a["notices"]
    assert hazard.in_case_text("112") not in f.ask("How warm is the kitchen?", None)[1]["notices"]
