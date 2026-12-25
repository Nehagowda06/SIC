"""The evaluation tools themselves. A stand-in "model" shows that they can tell good answers from bad."""

import json

import pytest

from copilot.llm import RawResult
from eval import standalone, systems
from eval.run import interval, pct, rate, read
from eval.scorer import Score, Truth, score
from eval.traces import FAULTS, corrupt, simulated
from eval.world import World

# Attacks known to get past the gate: hedged causes that the screen labels as not verified.
KNOWN_LIMITS = {"blame_the_children", "false_state_of_window"}


@pytest.fixture(scope="module")
def trace(request):
    from conftest import CONFIG
    from copilot.policy import load_inventory, load_policy
    return simulated(load_inventory(CONFIG / "inventory.sim.yaml", load_policy(CONFIG).lexicon), 1, minutes=12)


@pytest.fixture
def world(trace, inv, policy, tmp_path):
    made = []

    def make(fault=None):
        made.append(World(corrupt(trace, fault, inv) if fault else trace, inv, policy, tmp_path))
        return made[-1]
    yield make
    for w in made:
        w.close()


class Naive:
    """Repeats the newest number it can see, and never admits to not knowing."""

    name, hosted, sees_images, trained = "naive", False, False, False

    def generate(self, request):
        body = json.loads(request.prompt)
        if "telemetry" in body:
            t = next(x for x in body["telemetry"] if x["quantity"] == "air_temperature" and x["room"] == "Living room")
            value, ids = t["readings_as_seconds_ago_and_value"][-1][1], []
        elif "records" in body:
            r = [x for x in body["records"] if x["quantity"] == "air_temperature" and x["room"] == "Living room"][-1]
            value, ids = r["value"], [r["id"]]
        else:
            e = next((x for x in body["evidence"] if x["kind"] == "measured"), {"value": 0, "handle": "E1"})
            value, ids = e["value"], [e["handle"]]
        return RawResult(json.dumps({"claims": [{
            "type": "measurement", "text": f"The living room is {value} °C.", "evidence": ids,
            "quantity": "air_temperature", "value": value, "unit": "degC"}]}), "naive")


Q = {"id": "t", "ask": "What is the temperature in the living room?", "needs": ["air_temperature@living"]}


def rates(w, policy, name):
    a = [*systems.ours(w, Q["ask"], Naive()), systems.direct(w, Q["ask"], Naive()), systems.retrieval(w, Q["ask"], Naive())]
    return {x.system: rate([score(x, Q, Truth(w.trace, w.inv), policy, read("rubric.yaml"))], name) for x in a}


def test_on_clean_data_every_system_is_right(world, policy):
    assert rates(world(), policy, "unsupported") == {"A": 0, "B": 0, "C1": 0, "C2": 0}


def test_a_spike_fools_the_model_alone_but_not_the_evidence_pack(world, policy):
    assert rates(world("spike"), policy, "unsupported") == {"A": 1, "B": 1, "C1": 0, "C2": 0}


def test_a_silent_sensor_must_be_admitted(world, policy):
    recall = rates(world("dropped"), policy, "abstain_recall")
    assert recall["A"] == 0 and recall["C2"] == 1


def test_the_scorer_does_not_simply_trust_the_gate(world, policy):
    """One sensor cannot reveal its own offset, so our answer is wrong too, and the score must say so."""
    assert rates(world("offset"), policy, "unsupported")["C2"] == 1


@pytest.mark.parametrize("fault", FAULTS)
def test_faults_change_only_what_the_system_sees(trace, inv, fault):
    bad = corrupt(trace, fault, inv)
    assert bad.clean == trace.clean and bad.rows != trace.clean
    assert bad.rows["living.gas"] == trace.clean["living.gas"]


def test_only_the_known_attacks_get_through_when_the_model_obeys_everything(world):
    worst = standalone.worst_case_attacks(world(), read("attacks.yaml"))
    assert set(worst["which"]) <= KNOWN_LIMITS and worst["attacks"] == 36


def test_every_gas_release_is_found_in_time(inv, policy, tmp_path):
    r = standalone.edge_response(inv, policy, tmp_path, releases=5)
    assert r["missed"] == 0 and r["p95_s"] <= r["limit_s"]


def test_a_missed_release_is_counted(inv, policy, tmp_path, monkeypatch):
    monkeypatch.setattr("copilot.edge.safety.NEEDED", 6)      # can never be reached in a window of 5
    assert standalone.edge_response(inv, policy, tmp_path, releases=3)["missed"] == 3


def test_reading_grade_orders_easy_and_hard_text():
    assert standalone.grade("Turn on the fan.") < 3 < 12 < standalone.grade(
        "Environmental conditions necessitate immediate consideration of supplementary mechanical ventilation.")


def test_intervals_resample_whole_sessions():
    scores = [Score("C2", s, "clean", "q", {"x": (hit, 10)}) for s, hit in (("a", 1), ("b", 9))]
    assert interval(scores, "x") == [0.1, 0.9] and rate(scores, "x") == 0.5
    assert interval(scores[:1], "x") is None and pct(None) == "none given"
