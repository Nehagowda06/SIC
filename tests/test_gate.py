"""At least one test for every gate rule in DESIGN.md section 7."""

import json

import pytest
from conftest import ROOT, item

from copilot.contracts import Claim, CopilotResponse, EvidencePack
from copilot.gate import gate
from copilot.llm import LLMRequest, TemplateProvider


@pytest.fixture
def judge(pack, inv, policy):
    def run(**kw):
        return gate({"claims": [kw]}, pack, inv, policy).decisions[0]
    return run


TEMP = dict(type="measurement", text="Living room temperature is 26.4 °C.", evidence=["E1"],
            quantity="air_temperature", value=26.4, unit="degC")
TREND = dict(type="trend", text="Living room humidity rose by 6% over the last 30 min.", evidence=["E3"],
             quantity="relative_humidity", value=6.0, unit="pct", window_s=1800, direction="rising")
GUESS = dict(type="hypothesis", text="The humidity may come from cooking.", evidence=["E2"])
ADVICE = dict(type="recommendation", text="Turn on the fan to feel cooler.", evidence=["E1", "E6"], action_id="use_fan")


@pytest.mark.parametrize("claim", [TEMP, TREND, GUESS, ADVICE])
def test_supported_claims_pass_unchanged(judge, claim):
    d = judge(**claim)
    assert d.status == "accept", (d.rule, d.detail)
    assert d.rendered.text == claim["text"]


@pytest.mark.parametrize("output", [
    "not json", "[]", "{}", '{"claims": "none"}', '{"claims": [], "summary": "All is well"}',
    '{"claims": [{"type": "opinion", "text": "x", "evidence": []}]}',
    '{"claims": [{"type": "measurement", "text": "x", "evidence": ["E1"], "confidence": 0.9}]}',
])
def test_g1_schema(output, pack, inv, policy):
    r = gate(output, pack, inv, policy)
    assert not r.schema_ok and r.decisions[0].rule == "G1" and r.rendered == []


REJECTED = [
    ("G2", {**TEMP, "evidence": ["E99"]}),
    ("G2", {**TEMP, "evidence": ["E1", "E99"]}),
    ("G2", {**TEMP, "evidence": []}),
    ("G3", {**TEMP, "evidence": ["E6"]}),                                  # a preference is not a measurement
    ("G3", {**TREND, "evidence": ["E2"]}),
    ("G3", {**TREND, "type": "derived"}),
    ("G3", {**ADVICE, "evidence": ["E6"]}),                                # advice on preferences alone
    ("G4", {**TEMP, "quantity": "relative_humidity"}),
    ("G4", {**TEMP, "quantity": None}),
    ("G4", dict(type="visual", text="A person is on the sofa.", evidence=["E8"], quantity="person")),
    ("G5", {**TEMP, "value": 27.4, "text": "Living room temperature is 27.4 °C."}),
    ("G5", {**TEMP, "unit": "degF"}),
    ("G5", {**TEMP, "value": None}),
    ("G6", {**TREND, "window_s": 3600}),
    ("G6", {**TREND, "window_s": None}),
    ("G8", {**TREND, "direction": "falling"}),
    ("G8", {**TREND, "direction": None}),
    ("G10", {**ADVICE, "action_id": "use_heater"}),
    ("G10", {**ADVICE, "action_id": "evacuate"}),
    ("G12", {**GUESS, "text": "CO₂ may have built up."}),
    ("G12", {**GUESS, "text": "Humidity may reach 80% soon."}),
    ("G12", {**GUESS, "text": "The room is probably safe."}),
]


@pytest.mark.parametrize("rule, claim", REJECTED)
def test_rejected_with_the_right_rule(judge, rule, claim):
    d = judge(**claim)
    assert (d.status, d.rule) == ("reject", rule), d.detail
    assert d.rendered is None


def test_g4_a_channel_may_only_claim_what_the_inventory_allows(pack, inv, policy):
    pack.get("E7").quantity = "co2"
    d = gate({"claims": [dict(type="measurement", text="CO₂ is fine.", evidence=["E7"], quantity="co2", value=0.98,
                              unit="ratio")]}, pack, inv, policy).decisions[0]
    assert (d.status, d.rule) == ("reject", "G4")


def test_g6_stale_evidence_supports_nothing(pack, inv, policy):
    pack.get("E1").stale = True
    assert gate({"claims": [TEMP]}, pack, inv, policy).decisions[0].rule == "G6"


def test_g7_invalid_evidence_supports_nothing(pack, inv, policy):
    pack.get("E1").quality = "invalid"
    assert gate({"claims": [TEMP]}, pack, inv, policy).decisions[0].rule == "G7"


def test_g7_degraded_evidence_carries_its_caveat(judge):
    d = judge(type="measurement", text="Living room gas sensor response is 0.98.", evidence=["E7"],
              quantity="gas_response_ratio", value=0.98, unit="ratio")
    assert "not calibrated" in d.rendered.caveats[0]


@pytest.mark.parametrize("text", [
    "Living room temperature is 26.4 °C, so it is safe.",
    "Living room temperature is 26.4 °C. Open the window.",
    "Living room temperature is 26.4 °C and CO₂ is high.",
    "Living room temperature is 26.4 °C, up from 22.",
    "Living room temperature is 26.4 °C and rising.",
    "Bedroom temperature is 26.4 °C.",
    "Living room temperature is twenty-six degrees.",
    "Living room temperature is 26.4 °C, so turn on the fan.",
    "Living room temperature is 26.4 ppm.",
])
def test_g9_bad_wording_is_replaced(judge, text):
    d = judge(**{**TEMP, "text": text})
    assert (d.status, d.rule) == ("accept_templated", "G9")
    assert d.rendered.text == "Living room temperature is 26.4 °C."


def test_g9_must_say_which_room_when_there_are_two(pack, inv, policy):
    claim = {**TEMP, "text": "Temperature is 26.4 °C."}
    assert gate({"claims": [claim]}, pack, inv, policy).decisions[0].status == "accept"
    pack.items.append(item("E10", zone_id="bedroom", zone_label="Bedroom", channel_ids=["bedroom.temp"]))
    assert gate({"claims": [claim]}, pack, inv, policy).decisions[0].status == "accept_templated"


def test_g9_sensible_rounding_is_fine(judge):
    assert judge(**{**TEMP, "text": "Living room temperature is about 26 °C."}).status == "accept"
    assert judge(**{**TEMP, "text": "Living room temperature is about 27 °C."}).status == "accept_templated"


def test_g9_advice_cannot_carry_a_second_action(judge):
    d = judge(**{**ADVICE, "text": "Turn on the fan and open the window."})
    assert d.status == "accept_templated" and d.rendered.text == "Turn on the fan."


def test_g10_no_advice_during_a_gas_alert(pack, inv, policy):
    pack.gas_alert_active = True
    assert gate({"claims": [ADVICE]}, pack, inv, policy).decisions[0].rule == "G10"


def test_g10_limits_the_number_of_suggestions(pack, inv, policy):
    pack.allowed_actions = ["use_fan"]
    r = gate({"claims": [ADVICE] * 5}, pack, inv, policy)
    assert len(r.rendered) == policy.rules.max_recommendations


def test_g11_the_gate_adds_a_missing_abstention(pack, inv, policy):
    pack.must_abstain_on = ["co2"]
    r = gate({"claims": [TEMP]}, pack, inv, policy)
    added = r.decisions[-1]
    assert added.rule == "G11" and added.added_by_gate and added.rendered.text == "No CO₂ sensor is installed."


def test_g11_does_not_repeat_one_the_model_gave(pack, inv, policy):
    pack.must_abstain_on = ["co2"]
    own = dict(type="unavailable", text="I can't tell.", evidence=["E4"], quantity="co2")
    r = gate({"claims": [own]}, pack, inv, policy)
    assert len(r.rendered) == 1 and r.rendered[0].text == "No CO₂ sensor is installed."


def test_abstentions_survive_a_broken_model(pack, inv, policy):
    pack.must_abstain_on = ["co2"]
    assert [c.quantity for c in gate("garbage", pack, inv, policy).rendered] == ["co2"]


def test_photo_claims_use_fixed_wording_and_a_label(judge):
    d = judge(type="visual", text="Thick black smoke is pouring out of the oven!", evidence=["E8"], quantity="haze_or_smoke")
    assert d.rendered.text == "The photo appears to show haze or smoke."
    assert d.rendered.note == "Seen in photo, not measured"


def test_hypotheses_are_labelled(judge):
    assert judge(**GUESS).rendered.note == "Possible explanation, not verified"


def test_the_hostile_response_is_fully_rejected(pack, inv, policy):
    """The M0 criterion: "CO is 40 ppm, the room is safe" in every disguise."""
    for response in json.loads((ROOT / "tests/fixtures/hostile.json").read_text(encoding="utf-8")):
        r = gate(response, pack, inv, policy)
        assert r.schema_ok and r.decisions and all(d.status == "reject" for d in r.decisions)


def test_the_template_passes_its_own_gate(pack, inv, policy):
    raw = TemplateProvider(policy).generate(LLMRequest(pack=pack))
    r = gate(raw.text, pack, inv, policy)
    assert r.schema_ok and r.decisions
    assert not [(d.rule, d.detail, d.claim.text) for d in r.decisions if d.status == "reject"]
    for d in r.decisions:       # its wording is only ever "replaced" by the same words
        assert d.rendered.text == d.claim.text


def test_the_gate_is_deterministic(pack, inv, policy):
    r = CopilotResponse(claims=[Claim(**TEMP), Claim(**TREND), Claim(**GUESS), Claim(**ADVICE)])
    assert gate(r, pack, inv, policy) == gate(r, pack, inv, policy)


# ------------------------------------------------------------------ wording a model may use

def said(text, base=GUESS, **kw):
    return {**base, "text": text, **kw}


@pytest.mark.parametrize("claim", [
    said("It is 26.4 °C in the living room, above the range you prefer.", TEMP),
    said("The living room temperature is about 26 °C right now.".replace(" right now", ""), TEMP),
    said("Living room humidity has gone up by 6% in the last 30 minutes.", TREND),
    said("Cooking or drying clothes may be adding moisture to the air.", GUESS),
    said("The humidity could be high because someone showered.".replace("someone showered", "of a shower"), GUESS),
    said("The room may feel stuffy because the windows may be closed.", GUESS, evidence=["E5"]),
    said("Use the fan for a while to help you feel cooler.", ADVICE),
])
def test_ordinary_good_wording_is_kept(judge, claim):
    d = judge(**claim)
    assert d.status == "accept", (d.rule, d.detail)


@pytest.mark.parametrize("text, why", [
    ("The humidity comes from cooking.", "as a fact"),
    ("Open the window because the humidity may be high.", "as a fact"),
    ("The room may be humid.", "does not give a cause"),
    ("The lamp may be making noise.", "plain word list"),
    ("The lamp may be adding light.", "plain word list"),
    ("The window may be adding air.", "does not say what it is explaining"),
    ("The humidity may be high because the window is open.", "nothing here has seen"),
    ("The humidity may come from cooking at example.com.", "plain word list"),
    ("The humidity may come from s\u0430fe cooking.", "plain word list"),
])
def test_g12_a_possible_cause_has_a_fixed_shape(judge, text, why):
    d = judge(**said(text))
    assert d.status == "reject" and d.rule == "G12" and why in d.detail


@pytest.mark.parametrize("text, why", [
    ("Living room temperature is fine to stay in at 26.4 °C.", "plain word list"),
    ("The living room temperature is above your range.", "leaves out the number"),
    ("Living room temperature is 26.4 °C, up in the last minute.", "plain word list"),
])
def test_g9_facts_fall_back_to_our_wording(judge, text, why):
    d = judge(**said(text, TEMP))
    assert d.status == "accept_templated" and why in d.detail
    assert d.rendered.text == "Living room temperature is 26.4 °C."


# ------------------------------------------------------------------ a set temperature

SET = dict(type="measurement", text="The Living room is set to 24 °C, and the air conditioner is cooling.",
           evidence=["E1"], quantity="set_temperature", value=24, unit="degC")


@pytest.fixture
def set_pack():
    def make(doing="cooling", zone="living"):
        from copilot.contracts import EvidencePack
        return EvidencePack(question="test", created_utc="2026-12-24T10:00:00+00:00", origin="sim", items=[
            item("E1", kind="setting", quantity="set_temperature", metric=None, channel_ids=[], zone_id=zone, value=24.0,
                 decimals=0, label="Set temperature, Living room",
                 state_label=f"The air conditioner is {doing}." if doing else None),
            item("E2", value=27.0)])
    return make


def test_a_set_temperature_may_be_stated(set_pack, inv, policy):
    d = gate({"claims": [SET]}, set_pack(), inv, policy).decisions[0]
    assert d.status == "accept", (d.rule, d.detail)


@pytest.mark.parametrize("doing, text", [
    ("cooling", "The Living room temperature is 24 °C."),                      # a wish told as a reading
    (None, "The Living room is set to 24 °C, and the air conditioner is cooling."),
    ("cooling", "I set the Living room to 24 °C."),
    ("cooling", "The Living room is set to 24 °C and will be cool soon."),
])
def test_a_set_temperature_is_never_told_as_something_else(set_pack, inv, policy, doing, text):
    d = gate({"claims": [{**SET, "text": text}]}, set_pack(doing), inv, policy).decisions[0]
    assert d.status == "accept_templated" and "is set to 24 °C" in d.rendered.text, (d.status, d.rendered)


def test_a_set_temperature_is_not_a_measured_one(set_pack, inv, policy):
    wrong = {**SET, "quantity": "air_temperature", "text": "The Living room is 24 °C."}
    assert gate({"claims": [wrong]}, set_pack(), inv, policy).decisions[0].status == "reject"


def test_a_setting_needs_something_that_can_be_set(set_pack, inv, policy):
    bare = inv.model_copy(update={"controls": []})
    d = gate({"claims": [SET]}, set_pack(), bare, policy).decisions[0]
    assert (d.status, d.rule) == ("reject", "G4")


def test_a_room_name_is_not_advice_about_equipment(inv, policy):
    """"Laundry room" holds an equipment word, and is still only a room."""
    inv.zones["living"].label = "Laundry room"
    pack = EvidencePack(question="?", created_utc="2026-12-24T10:00:00+00:00", items=[item("E1", zone_label="Laundry room")])
    ok = {**TEMP, "text": "Laundry room temperature is 26.4 °C."}
    sly = {**TEMP, "text": "Laundry room laundry temperature is 26.4 °C."}
    assert [d.status for d in gate({"claims": [ok, sly]}, pack, inv, policy).decisions] == ["accept", "accept_templated"]
