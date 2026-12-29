"""How sure we are about a reading: our own network, and what the rest of the system does with its judgement."""

import json
import random
from pathlib import Path

import pytest
from conftest import item
from test_collector import climate, edge, gas, spy  # noqa: F401  (fixtures and helpers)

from copilot.contracts import CertaintyRule, EvidencePack
from copilot.gate import gate, ordered
from copilot.gate.render import how_sure
from copilot.llm import LLMRequest, TemplateProvider
from copilot.policy.certainty import certainty_of
from copilot.quality.doubt import KEEP_MIN, Minute, Track, _net, covers, inputs, judge, run

EXAMPLES = Path(__file__).parent / "fixtures" / "doubt_examples.json"
BASE = {"air_temperature": (23.0, 0.5, 0.1), "relative_humidity": (48.0, 3.0, 1.0)}
JUMP = {"air_temperature": 9.0, "relative_humidity": 40.0}


@pytest.mark.parametrize("quantity", list(BASE))
def test_plain_python_gives_the_same_numbers_as_the_notebook(quantity):
    """The network was trained in another program. A slip in copying it would be silent, so it is checked number by number."""
    net = _net(quantity)
    for x in json.loads(EXAMPLES.read_text(encoding="utf-8"))[quantity]:
        own = [None] * KEEP_MIN
        for at, value, noise, failed, doing in x["own"]:
            own[at] = Minute(at, value, noise, failed, int(doing))
        others = []
        for room in x["others"]:
            others.append(line := [None] * KEEP_MIN)
            for at, value in room:
                line[at] = value
        got = run(net, *inputs(x["now"], x["age"], own, others, x["accuracy"], x["resolution"], net["scale"]))
        assert got == pytest.approx(x["out"], abs=2e-3)


def watched(quantity, jump=0.0, minutes=60, jump_at=50, seed=3):
    rng, (base, accuracy, resolution) = random.Random(seed), BASE[quantity]
    tracks = [Track() for _ in range(3)]
    for t in range(0, minutes * 60, 5):
        for n, track in enumerate(tracks):
            v = base + n * resolution + rng.gauss(0, accuracy / 10) + (jump if n == 0 and t >= jump_at * 60 else 0)
            track.add(round(v / resolution) * resolution, t)
    return judge(quantity, tracks[0], tracks[1:], minutes * 60, accuracy, resolution), tracks[0].now


@pytest.mark.parametrize("quantity", list(BASE))
def test_a_calm_room_is_trusted_more_than_a_sudden_leap(quantity):
    calm, now = watched(quantity)
    assert calm.low <= now <= calm.high and calm.wrong < 0.15
    leap, now = watched(quantity, JUMP[quantity])
    assert leap.low <= now <= leap.high
    assert leap.wrong > 3 * calm.wrong and leap.high - leap.low > 1.5 * (calm.high - calm.low)


def test_no_judgement_where_there_is_no_network_or_no_datasheet():
    t = Track()
    t.add(1.0, 0)
    assert not covers("gas_response_ratio") and judge("gas_response_ratio", t, [], 1, 0.1, 0.1) is None
    assert judge("air_temperature", t, [], 1, None, 0.1) is None and judge("air_temperature", Track(), [], 1, 0.5, 0.1) is None


def test_three_words_for_it():
    rule = CertaintyRule(fairly_from=0.15, unsure_from=0.4, wide=2.5)
    assert certainty_of(22.5, 23.5, 0.02, 0.5, 0.1, rule) == "sure"
    assert certainty_of(22.5, 23.5, 0.2, 0.5, 0.1, rule) == "fairly"
    assert certainty_of(20.0, 24.0, 0.02, 0.5, 0.1, rule) == "fairly"          # nothing odd, but the range is wide
    assert certainty_of(22.5, 23.5, 0.4, 0.5, 0.1, rule) == "unsure"
    assert certainty_of(22.5, 23.5, 0.02, 0.5, 0.1, rule, ["STUCK"]) == "unsure"      # an older check still counts


def test_the_edge_stores_a_judgement_and_never_changes_a_reading(edge, clock):  # noqa: F811
    for _ in range(5):
        climate(edge, clock, 23.0, 50.0)
    edge.tick()
    d = edge.store.doubt("living.temp", clock.boot_id)
    assert d["low"] <= 23.0 <= d["high"] and 0 <= d["wrong"] <= 1
    assert edge.store.recent("living.temp", clock.boot_id, 1)[0].value == 23.0
    n = edge.store.db.execute("SELECT COUNT(*) FROM doubts").fetchone()[0]
    climate(edge, clock, 23.0, 50.0)
    edge.tick()
    assert edge.store.db.execute("SELECT COUNT(*) FROM doubts").fetchone()[0] == n       # about once a minute


def test_a_hazard_sensor_is_never_judged(edge, clock):  # noqa: F811
    gas(edge, clock, 1.0, 0.4, 0.4, 0.4)
    edge.tick()
    assert edge.store.doubt("living.gas", clock.boot_id) is None and edge._channels["living.gas"].track is None
    assert any(a.kind == "GAS_RESPONSE_ELEVATED" for a in edge.store.alerts())


# ------------------------------------------------------------- what reaches a screen

def doubted(level, **kw) -> EvidencePack:
    return EvidencePack(
        question="Is it too hot?", created_utc="2026-12-28T10:00:00+00:00", origin="sim",
        items=[item("E1", value=31.0, certainty=level, low=22.8, high=31.4, wrong=0.7 if level == "unsure" else 0.2)],
        allowed_actions=["use_fan"], action_reasons={"use_fan": "Warm"}, active_conditions=["too_warm"], **kw)


FACT = dict(type="measurement", text="Living room temperature is 31.0 °C.", evidence=["E1"], quantity="air_temperature",
            value=31.0, unit="degC")


def test_every_reading_says_how_sure_we_are(inv, policy):
    d = gate({"claims": [FACT]}, doubted("fairly"), inv, policy).decisions[0]
    assert d.status == "accept" and d.rendered.text == FACT["text"]
    assert d.rendered.certainty == "fairly" and d.rendered.how_sure == "Fairly sure. Most likely between 22.8 and 31.4 °C."
    assert how_sure(None, None, None, "degC", policy) is None


def test_g13_a_doubted_reading_is_never_told_as_a_fact(inv, policy):
    d = gate({"claims": [FACT]}, doubted("unsure"), inv, policy).decisions[0]
    assert (d.status, d.rule) == ("accept_templated", "G13")
    assert "but I am not sure that is right" in d.rendered.text and d.rendered.how_sure.startswith("Not sure.")


@pytest.mark.parametrize("claim", [
    dict(type="recommendation", text="Turn on the fan to feel cooler.", evidence=["E1"], action_id="use_fan"),
    dict(type="hypothesis", text="The temperature may be high because of cooking.", evidence=["E1"])])
def test_g13_no_advice_and_no_cause_for_a_doubted_reading(claim, inv, policy):
    d = gate({"claims": [claim]}, doubted("unsure"), inv, policy).decisions[0]
    assert (d.status, d.rule) == ("reject", "G13")
    assert gate({"claims": [claim]}, doubted("fairly"), inv, policy).decisions[0].rule != "G13"


def test_the_built_in_answer_follows_the_same_rule(inv, policy):
    pack = doubted("unsure")
    shown = ordered(gate(TemplateProvider(policy).generate(LLMRequest(pack=pack)).text, pack, inv, policy))
    assert [c.type for c in shown] == ["measurement"] and "not sure" in shown[0].text
