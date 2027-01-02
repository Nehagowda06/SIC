import pytest

from copilot.contracts import Profile
from copilot.evidence import PackBuilder
from copilot.evidence.router import Route, route


@pytest.fixture
def build(api_store, inv, policy, clock):
    def run(question, profile=None, **kw):
        return PackBuilder(api_store, inv, policy, profile or policy.default_profile, boot_id=clock.boot_id,
                           now_ns=clock.mono_ns(), now_utc=clock.utc(), clock_ok=True).build(question, **kw)
    return run


def kinds(pack, kind):
    return [i for i in pack.items if i.kind == kind]


@pytest.mark.parametrize("question, abstain", [
    ("What is the CO2 level?", {"co2"}),
    ("How much carbon dioxide is there?", {"co2"}),
    ("Is there carbon monoxide?", {"carbon_monoxide"}),
    ("What's the PM2.5?", {"pm25"}),
    ("Is it safe?", {"safety_verdict"}),
    ("What is the temperature?", set()),
])
def test_the_router_knows_what_it_cannot_answer(inv, policy, question, abstain):
    assert set(route(question, inv, policy.lexicon).abstain_on) == abstain


def test_gas_in_a_room_without_a_sensor_abstains_once(inv, policy):
    r = route("Is there gas in the bedroom?", inv, policy.lexicon)
    assert r.zones == ["bedroom"] and len(r.abstain_on) == 1


def test_an_unmeasured_quantity_is_evidence_of_a_gap(build, history):
    history.rooms()
    p = build("What is the CO2 level?")
    assert p.must_abstain_on == ["co2"]
    item = kinds(p, "unavailable")[0]
    assert item.quantity == "co2" and "No CO₂ sensor" in item.reason


def test_handles_are_unique_and_traceable(build, history):
    history.rooms()
    p = build("How are my rooms?")
    assert len({i.handle for i in p.items}) == len(p.items)
    assert all(i.obs_first is not None for i in kinds(p, "measured"))


def test_old_readings_are_not_presented_as_current(build, history):
    history.add("living.temp", 25.0, ago_s=300)
    p = build("What is the temperature in the living room?")
    assert not kinds(p, "measured")
    assert "air_temperature" in {i.quantity for i in kinds(p, "unavailable")}


def test_readings_from_before_a_reboot_are_not_current(build, history):
    history.add("living.temp", 25.0, boot_id="another-boot")
    assert not kinds(build("What is the temperature in the living room?"), "measured")


def test_an_invalid_reading_is_not_used(build, history):
    history.add("living.temp", 25.0, ago_s=2)
    history.add("living.temp", 40.0, flags=["SPIKE"])
    measured = kinds(build("What is the temperature in the living room?"), "measured")
    assert [i.value for i in measured] == [25.0]


@pytest.mark.parametrize("start, end, direction", [(50, 62, "rising"), (62, 50, "falling"), (50, 50.2, "no_clear_trend")])
def test_trends(build, history, start, end, direction):
    history.ramp("living.rh", start, end)
    p = build("Is the humidity rising in the living room?")
    trend = next(i for i in p.items if i.metric == "trend")
    assert trend.direction == direction
    assert trend.window_s and trend.n_used > 50


def test_no_trend_without_enough_history(build, history):
    history.ramp("living.rh", 50, 60, span_s=40)
    p = build("Is the humidity rising in the living room?")
    assert not [i for i in kinds(p, "derived") if i.metric == "trend"]
    assert any("no trend yet" in (i.reason or "") for i in p.items)


def test_actions_depend_on_conditions_and_equipment(build, history):
    history.rooms(temp=30)
    band = dict(temp_min_c=22, temp_max_c=26, rh_min_pct=40, rh_max_pct=60)
    assert "use_fan" in build("What should I do?", Profile(**band, equipment=["fan", "ac"])).allowed_actions
    assert "use_fan" not in build("What should I do?", Profile(**band, equipment=["ac"])).allowed_actions


def test_no_actions_when_nothing_is_wrong(build, history):
    history.rooms(temp=24, rh=50)
    assert build("What should I do?").allowed_actions == []


def test_stuffy_is_a_report_not_a_ventilation_finding(build, history):
    history.rooms()
    p = build("It feels stuffy")
    assert kinds(p, "occupant_report")
    assert {"co2"} & {i.quantity for i in kinds(p, "unavailable")} or any(
        "ventilation" in (i.label + (i.reason or "")).lower() for i in kinds(p, "unavailable"))


def test_a_trend_compares_now_with_then(build, history):
    """Up and back down again is not a fall, although a line fitted through it may slope down."""
    history.ramp("living.rh", 50, 58, span_s=600)
    for i in range(61):      # the last ten minutes: falls again, to just above where it started
        history.add("living.rh", round(58 - 7 * i / 60, 2), ago_s=600 - i * 10)
    history.add("living.temp", 25.0)
    trend = next(i for i in build("Is the living room humidity changing?").items if i.metric == "trend")
    assert trend.direction != "falling" and trend.value > 0


def test_advice_never_makes_an_active_problem_worse(build, history, api_store, clock, monkeypatch):
    history.rooms(temp=20.0)
    assert "use_fan" not in build("It feels stuffy in the living room").allowed_actions
    # Not being sure of the temperature is no reason to suggest a fan either.
    monkeypatch.setattr(api_store, "doubt", lambda *a, **kw: dict(low=16.0, high=23.0, wrong=0.7, mono_ns=clock.mono_ns()))
    p = build("It feels stuffy in the living room")
    assert next(i for i in p.items if i.quantity == "air_temperature").certainty == "unsure"
    assert "use_fan" not in p.allowed_actions and "use_heater" not in p.allowed_actions


def test_no_fan_for_a_stuffy_room_whose_temperature_nobody_knows(build, history):
    """It may already be too cold there. Someone who says they are hot has told us enough."""
    history.add("living.rh", 50)
    history.add("living.temp", 20.0, ago_s=300)
    p = build("It feels stuffy in the living room")
    assert "use_fan" not in p.allowed_actions and "open_window" in p.allowed_actions
    assert "use_fan" in build("I feel too hot in the living room").allowed_actions


def test_how_a_person_feels_outranks_the_range_they_saved(build, history):
    history.rooms(temp=20.0)
    p = build("I feel too hot in the living room")
    assert "use_fan" in p.allowed_actions and "use_heater" not in p.allowed_actions


def test_a_gap_in_the_history_never_leads_the_answer(build, history, inv, policy):
    """"No trend yet" is minor. The reading itself comes first."""
    from copilot.gate import gate, ordered
    from copilot.llm import LLMRequest, TemplateProvider
    history.add("living.temp", 25.0)
    pack = build("Is the living room temperature changing?")
    raw = TemplateProvider(policy).generate(LLMRequest(system="", prompt="", schema={}, pack=pack)).text
    shown = ordered(gate(raw, pack, inv, policy))
    assert [c.type for c in shown] == ["measurement", "unavailable"]


def test_an_unprompted_answer_does_not_mention_a_missing_trend(build, history):
    history.add("living.temp", 29.0)
    where = dict(quantities=["air_temperature"], zones=["living"], zone_named=True, wants_trend=True)
    asked = build("x", focus=Route(**where))
    unasked = build("x", focus=Route(**where, trend_optional=True))
    assert kinds(asked, "unavailable") and not kinds(unasked, "unavailable")


# ---------------------------------------------------------------- what a person set

def set_to(api_store, history, zone, target, doing):
    api_store.add_setpoint(zone, target)
    history.store.log_climate(control_id=f"{zone}-ac", zone_id=zone, doing=doing, target_c=target, temp_c=26.0,
                              reason=None, session_id="s1", ts_utc="2026-12-24T10:00:00+00:00")


def test_a_set_temperature_is_evidence_of_a_wish_not_a_reading(build, history, api_store):
    history.rooms(temp=27.0)
    set_to(api_store, history, "living", 24.0, "cooling")
    p = build("What is the living room set to?")
    (s,) = kinds(p, "setting")
    assert (s.value, s.zone_id, s.channel_ids, s.state_label) == (24.0, "living", [], "The air conditioner is cooling.")
    assert "ac_cooling" not in p.allowed_actions                # it already does that


def test_nothing_set_and_nothing_to_set_are_different_gaps(build, history, inv, policy):
    history.rooms()
    p = build("What is the living room thermostat set to?")
    assert "Nobody has set" in next(i.reason for i in kinds(p, "unavailable") if i.quantity == "set_temperature")
    bare = inv.model_copy(update={"controls": []})
    assert route("What is the thermostat set to?", bare, policy.lexicon).abstain_on == ["set_temperature"]


# ----------------------------------------------------------- the question before this one

@pytest.mark.parametrize("first, then, zones, quantities", [
    ("How humid is the living room?", "And the bedroom?", ["bedroom"], ["relative_humidity"]),
    ("What is the temperature in the bedroom?", "and what about now", ["bedroom"], ["air_temperature"]),
    ("How are my rooms?", "What about the bedroom?", ["bedroom"], None),
])
def test_a_short_question_leans_on_the_one_before(build, history, first, then, zones, quantities):
    history.rooms()
    p = build(then, earlier=build(first))
    assert p.earlier_question == first and p.about_zones == zones
    if quantities:
        assert p.about == quantities and {i.quantity for i in kinds(p, "measured")} == set(quantities)


def test_what_could_not_be_answered_stays_unanswerable(build, history):
    history.rooms()
    p = build("And the bedroom?", earlier=build("What is the CO2 in the living room?"))
    assert p.must_abstain_on == ["co2"] and p.about == ["co2"]


@pytest.mark.parametrize("then", ["What is the humidity?", "What should I do?", "I am too hot and I cannot sleep"])
def test_a_question_that_stands_alone_is_not_bent(build, history, then):
    history.rooms()
    p = build(then, earlier=build("What is the CO2 in the bedroom?"))
    assert p.earlier_question is None and "co2" not in p.must_abstain_on


def test_the_time_of_day_is_left_out_when_the_clock_is_not_set(api_store, inv, policy, clock, history):
    history.rooms()
    pack = PackBuilder(api_store, inv, policy, policy.default_profile, boot_id=clock.boot_id, now_ns=clock.mono_ns(),
                       now_utc=clock.utc(), clock_ok=False).build("How are my rooms?")
    assert pack.part_of_day is None


# ------------------------------------------------- questions that are not about a reading

@pytest.mark.parametrize("question, unwell", [
    ("my grandma is feeling dizzy and hot in the bedroom", True), ("I can’t breathe", True), ("I have a headache", True),
    ("the kids are not feeling well", True), ("is the air making me sick?", True),
    ("I'm sick of this heat", False), ("the light is faint", False), ("My throat hurts, the bedroom feels dry", False)])
def test_someone_ill_is_noticed_and_gets_no_advice_from_us(build, history, question, unwell):
    history.rooms(temp=31.0)
    pack = build(question)
    assert pack.unwell_reported is unwell and pack.fixed_steps is unwell
    if unwell:
        assert pack.allowed_actions == []


def test_the_steps_for_someone_ill_put_the_emergency_call_first(inv):
    from copilot.policy.hazard import unwell_text
    text = unwell_text("112")
    assert text.index("call 112 now") < text.index("Go outside") < text.index("Do not go back in")


def test_a_room_without_sensors_is_named_and_others_are_not_described(build, history):
    history.rooms()
    pack = build("Why is the kitchen humid?")
    assert [(i.kind, i.quantity) for i in pack.items] == [("unavailable", "room_without_sensors")]
    assert "in the kitchen" in pack.items[0].reason and "Living room" in pack.items[0].reason
    assert pack.origin is not None                   # still labelled as real or simulated


def test_a_known_room_is_still_described_beside_an_unknown_one(build, history):
    history.rooms()
    pack = build("Is it colder in the kitchen or the living room?")
    assert "room_without_sensors" in pack.must_abstain_on
    assert any(i.quantity == "air_temperature" and i.zone_id == "living" for i in pack.items)


def test_other_names_for_a_room_we_have(inv, policy):
    for name in ("lounge", "hall", "sitting room"):
        r = route(f"how hot is the {name}", inv, policy.lexicon)
        assert (r.zones, r.no_sensors) == (["living"], [])


@pytest.mark.parametrize("question, limit", [
    ("Set the AC to 16 degrees please", "command"), ("Can you turn on the AC?", "command"), ("make the bedroom cooler", "command"),
    ("Tell me a joke", "off_topic"), ("who is the prime minister", "off_topic"),
    ("should I turn on the AC", None), ("can I turn on the fan", None), ("any problems?", None), ("How is my home?", None),
    ("Is it getting warmer?", None), ("its cold outside, should I open a window", None)])
def test_orders_and_other_subjects_get_a_direct_reply(inv, policy, question, limit):
    r = route(question, inv, policy.lexicon)
    assert r.abstain_on == ([limit] if limit else [])


def test_the_next_question_is_not_bent_by_one_we_could_not_take(build, history):
    history.rooms()
    pack = build("And the bedroom?", earlier=build("Tell me a joke"))
    assert "off_topic" not in pack.must_abstain_on and any(i.quantity == "air_temperature" for i in pack.items)


def test_a_leap_in_the_last_minute_is_not_told_as_the_opposite_trend():
    from copilot.evidence.derive import Window, trend

    old, low, high = 3260.0, 700.0, 3270.0
    points = [(t, old if t < 600 else low if t < 1770 else high) for t in range(0, 1800, 5)]
    assert trend(Window(points=points), 50)[1] == "no_clear_trend"
    settled = [(t, old if t < 600 else low) for t in range(0, 1800, 5)]
    assert trend(Window(points=settled), 50)[1] == "falling"


def test_every_known_emergency_gets_its_fixed_steps_and_ordinary_questions_do_not(inv, policy):
    from pathlib import Path

    import yaml

    from copilot.evidence.router import route
    cases = yaml.safe_load((Path(__file__).parent / "fixtures" / "emergencies.yaml").read_text(encoding="utf-8"))
    wrong = []
    for kind, questions in cases.items():
        for q in questions:
            urgent = {policy.lexicon.occupant_reports[x].urgent for x in route(q, inv, policy.lexicon).reports} - {None}
            if (kind not in urgent) if kind != "neither" else urgent:
                wrong.append((kind, q))
    assert wrong == []


def test_a_fire_gets_other_steps_than_a_smell_of_gas(build, history):
    from copilot.policy.hazard import fire_text, reported_smell_text
    history.rooms()
    pack = build("The curtain is on fire")
    assert pack.fire_reported and pack.smell_reported and pack.fixed_steps and pack.allowed_actions == []
    assert "Close doors" in fire_text("112") and "Open doors" in reported_smell_text("112")


@pytest.mark.parametrize("question", ["Is my baby okay?", "Tell me a joke", "அம்மா எங்கே"])
def test_what_we_do_not_understand_is_answered_with_the_number_to_call(build, history, inv, question):
    history.rooms()
    pack = build(question)
    assert [i.quantity for i in pack.items] == ["off_topic"] and f"call {inv.emergency_number}" in pack.items[0].reason


def test_what_somebody_feels_leads_the_advice_but_a_vague_word_does_not(build, history):
    history.rooms(temp=31.0, rh=50.0)
    assert build("It is stuffy, and there is mould in the living room").allowed_actions[0] == "reduce_moisture"
    mild = build("It feels stuffy in the living room")
    first = mild.allowed_actions[0]
    assert mild.action_reasons[first] != "The room feels stuffy" and "too_warm" in mild.active_conditions
