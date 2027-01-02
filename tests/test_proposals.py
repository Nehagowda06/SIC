"""The copilot offers, a person says yes, and only then something is set (DESIGN.md, rule 12)."""

import pytest
from conftest import CONFIG, History

from copilot.api.service import NotNow, Service
from copilot.contracts import Profile
from copilot.policy import load_inventory
from copilot.store import ApiStore


@pytest.fixture
def home(policy, clock, tmp_path):
    db = str(tmp_path / "flat.db")
    h = History(db, load_inventory(CONFIG / "inventory.sim-flat.yaml", policy.lexicon), clock)
    s = Service(db, policy, [], clock)
    s.history = h
    yield s
    s.close()
    h.store.close()


def air(home, **temps):
    """Every room is fine, except the ones given as living=(29, 50)."""
    for room in ("living", "bedroom", "kitchen", "bathroom"):
        t, rh = temps.get(room, (24.0, 50.0))
        home.history.add(f"{room}.temp", t)
        home.history.add(f"{room}.rh", rh)
    home.history.add("living.gas", 1.0, flags=["UNCALIBRATED"])


def asked(home, question, asked_from="monitor"):
    return home.resident_answer(home.ask(question, asked_from=asked_from))


def keys(answer):
    return [o["key"] for o in answer["offers"]]


def wishes(home):
    with ApiStore(home.db) as s:
        return s.setpoints(), s.switch_wishes()


def test_advice_becomes_an_offer_and_nothing_happens_before_the_yes(home):
    air(home, living=(29.0, 50.0))
    a = asked(home, "What should I do in the living room?")
    assert "climate:living:24" in keys(a) and wishes(home) == ({}, {})
    offer = next(o for o in a["offers"] if o["key"] == "climate:living:24")
    assert offer["ask"] == "Shall I set the living room to 24°?" and "22° to 26°" in offer["why"]
    assert home.allow(a["ask_id"], "climate:living:24").startswith("Done. You said yes")
    assert wishes(home)[0] == {"living": 24.0}
    again = home.resident_answer(a["ask_id"])
    assert "climate:living:24" not in keys(again) and len(again["allowed"]) == 1


def test_the_offer_is_for_the_room_that_needs_it(home):
    air(home, kitchen=(24.0, 80.0), bathroom=(24.0, 80.0))
    assert keys(asked(home, "What should I do?")) == ["switch:bathroom-exhaust:on"]      # the kitchen has nothing to switch
    air(home, kitchen=(30.0, 50.0))
    assert keys(asked(home, "What should I do?")) == []       # cooling another room would not help the kitchen


def test_how_a_person_feels_counts_for_more_than_the_range(home):
    air(home, living=(22.0, 50.0))
    assert "climate:living:21" in keys(asked(home, "I feel too hot in the living room"))


def test_the_middle_comes_from_the_persons_own_range(home):
    home.save_profile(Profile(temp_min_c=18, temp_max_c=21, rh_min_pct=30, rh_max_pct=60, equipment=[]))
    air(home, living=(27.0, 50.0))
    assert "climate:living:19.5" in keys(asked(home, "What should I do in the living room?"))


@pytest.mark.parametrize("order, expected", [
    ("Set the living room to 22", ["climate:living:22"]),
    ("set the bedroom to 21.5 degrees please", ["climate:bedroom:21.5"]),
    ("Set the living room to 12 degrees", ["climate:living:18"]),
    ("Turn off the AC in the living room", ["climate:living:off"]),
    ("Turn on the fan", ["switch:living-fan:on"]),
    ("Switch off the exhaust fan", ["switch:bathroom-exhaust:off"]),
    ("Make the living room cooler", ["climate:living:23"]),
    ("Raise the temperature in the bedroom by 2 degrees", ["climate:bedroom:26"]),
    ("Turn on the AC in the living room", ["climate:living:24"]),
    ("Set the living room to 300", []),
    ("Set the humidity to 40%", []),
    ("Set the kitchen to 22", []),
])
def test_an_order_is_asked_back_once(home, order, expected):
    air(home)
    a = asked(home, order)
    assert keys(a) == expected and wishes(home) == ({}, {})
    assert a["claims"][0]["text"].startswith("I set or switch something only when you say yes.")


def test_a_number_out_of_reach_is_explained(home):
    air(home)
    assert asked(home, "Set the living room to 12 degrees")["offers"][0]["why"] == "18° is the lowest that can be set here."


def test_only_what_was_offered_can_be_allowed(home):
    air(home, living=(29.0, 50.0))
    a = asked(home, "What should I do in the living room?")
    for key in ("climate:living:16", "climate:bedroom:24", "switch:living-fan:off", "x"):
        with pytest.raises(NotNow):
            home.allow(a["ask_id"], key)
    with pytest.raises(LookupError):
        home.allow(999, "climate:living:24")
    assert wishes(home) == ({}, {})


def test_no_offer_and_no_yes_while_gas_is_suspected(home):
    air(home, living=(29.0, 50.0))
    a = asked(home, "What should I do in the living room?")
    home.history.store.open_alert(
        kind="GAS_RESPONSE_ELEVATED", channel_id="living.gas", zone_id="living", text="Leave.", reason="r",
        boot_id="boot-1", session_id="s1", onset_mono_ns=1, raised_mono_ns=2, raised_utc="x", observation_ids=[1])
    with pytest.raises(NotNow, match="gas or smoke"):
        home.allow(a["ask_id"], "climate:living:24")
    assert keys(asked(home, "Set the living room to 22")) == [] and wishes(home) == ({}, {})


def test_no_yes_after_somebody_smelled_gas(home):
    air(home, living=(29.0, 50.0))
    a = asked(home, "What should I do in the living room?")
    assert keys(asked(home, "I smell gas")) == []
    with pytest.raises(NotNow, match="gas or smoke"):
        home.allow(a["ask_id"], "climate:living:24")


def test_an_old_offer_is_not_kept(home, monkeypatch):
    air(home, living=(29.0, 50.0))
    a = asked(home, "What should I do in the living room?")
    with ApiStore(home.db) as s:
        s.db.execute("UPDATE asks SET ts_utc = '2020-01-01T00:00:00.000+00:00'")
    with pytest.raises(NotNow, match="ask again"):
        home.allow(a["ask_id"], "climate:living:24")


def test_the_dashboard_gets_no_offers(home):
    air(home, living=(29.0, 50.0))
    i = home.ask("What should I do in the living room?", asked_from="dashboard")
    with pytest.raises(LookupError):
        home.allow(i, "climate:living:24")
    assert "offers" not in home.answer(i)


def test_a_new_tenant_starts_with_nothing_allowed(home):
    air(home, living=(29.0, 50.0))
    a = asked(home, "What should I do in the living room?")
    home.allow(a["ask_id"], "climate:living:24")
    home.set_switch("living-fan", True)
    home.new_tenant()
    assert wishes(home) == ({}, {})


# ------------------------------------------------------------- the Full scale board

@pytest.fixture
def best(policy, clock, tmp_path):
    db = str(tmp_path / "best.db")
    h = History(db, load_inventory(CONFIG / "inventory.board-flat.yaml", policy.lexicon), clock)
    s = Service(db, policy, [], clock)
    s.history = h
    for room in ("living", "bedroom", "kitchen", "bathroom"):
        h.add(f"{room}.temp", 24.0)
        h.add(f"{room}.rh", 50.0)
    for room in ("living", "kitchen"):
        h.add(f"{room}.gas", 0, flags=["UNCALIBRATED"])
    h.add("living.pm25", 8)
    yield s
    s.close()
    h.store.close()


def co2(home, living, bedroom):
    home.history.add("living.co2", living)
    home.history.add("bedroom.co2", bedroom)


def test_much_co2_brings_an_offer_of_fresh_air_for_that_room_only(best):
    co2(best, 700, 1900)
    a = asked(best, "What should I do?")
    assert keys(a) == ["switch:bedroom-fresh-air:on"]
    assert best.allow(a["ask_id"], "switch:bedroom-fresh-air:on") and wishes(best)[1] == {"bedroom-fresh-air": True}


def test_co2_is_told_with_its_number_and_never_as_a_verdict(best):
    co2(best, 700, 900)
    a = asked(best, "What is the CO2 level in the bedroom?")
    text = " ".join(c["text"] for c in a["claims"])
    assert "900 ppm" in text and "700" not in text and "safe" not in text.lower() and keys(a) == []


def test_a_stuffy_room_with_a_real_co2_sensor(best):
    co2(best, 700, 900)
    a = asked(best, "The bedroom feels stuffy")
    assert "900 ppm" in " ".join(c["text"] for c in a["claims"]) and "switch:bedroom-fresh-air:on" in keys(a)


@pytest.mark.parametrize("order, expected", [
    ("Turn on the fan", ["switch:living-fan:on"]),
    ("Turn on the fresh air fan in the bedroom", ["switch:bedroom-fresh-air:on"]),
    ("Turn off the exhaust fan in the kitchen", ["switch:kitchen-exhaust:off"])])
def test_the_right_fan_is_meant(best, order, expected):
    co2(best, 700, 900)
    assert keys(asked(best, order)) == expected


def test_particles_carry_their_unit(best):
    co2(best, 700, 900)
    assert "8 µg/m³" in " ".join(c["text"] for c in asked(best, "How dusty is the living room?")["claims"])


def test_the_kit_still_says_it_cannot_measure_co2(home):
    air(home)
    a = asked(home, "What is the CO2 level?")
    assert "No CO₂ sensor is installed" in a["claims"][0]["text"] and keys(a) == []


# ------------------------------------------------------------- Auto is a standing yes, for the saved range (22 to 26)

@pytest.fixture
def auto(home):
    home.set_auto(True)
    return home


@pytest.mark.parametrize("order, set_, switched", [
    ("Set the living room to 23", {"living": 23.0}, {}),
    ("Turn on the fan", {}, {"living-fan": True}),
])
def test_with_auto_an_order_inside_the_range_is_done_without_asking(auto, order, set_, switched):
    air(auto)
    a = asked(auto, order)
    assert wishes(auto) == (set_, switched) and a["offers"] == []
    assert len(a["allowed"]) == 1 and "without asking" in a["allowed"][0]
    assert not any("only when you say yes" in c["text"] for c in a["claims"])


@pytest.mark.parametrize("order, expected", [("Set the living room to 30", ["climate:living:30"]), ("Turn off the AC in the living room", ["climate:living:off"]),
                                             ("Switch off the exhaust fan", ["switch:bathroom-exhaust:off"])])
def test_with_auto_everything_else_is_still_asked(auto, order, expected):
    air(auto)
    assert keys(asked(auto, order)) == expected and wishes(auto) == ({}, {})


def test_a_room_that_auto_looks_after_is_left_to_it(auto):
    air(auto, living=(29.0, 50.0))
    a = asked(auto, "What should I do in the living room?")
    assert wishes(auto) == ({}, {}) and a["offers"] == []           # set by hand, Auto would stop there for two hours
    assert a["allowed"] == ["Auto is on and looks after the living room. You need not do anything."]


def test_how_a_person_feels_is_acted_on_inside_the_range_only(auto):
    air(auto, living=(25.5, 50.0))
    asked(auto, "I feel too hot in the living room")
    assert wishes(auto)[0] == {"living": 24.0}


def test_below_the_range_a_person_is_asked_even_with_auto(auto):
    air(auto, living=(22.0, 50.0))
    a = asked(auto, "I feel too hot in the living room")
    assert "climate:living:21" in keys(a) and wishes(auto)[0] == {}


@pytest.mark.parametrize("how", ["sensor", "person"])
def test_auto_never_switches_while_gas_is_suspected(auto, how):
    air(auto)
    if how == "sensor":
        auto.history.store.open_alert(
            kind="GAS_RESPONSE_ELEVATED", channel_id="living.gas", zone_id="living", text="Leave.", reason="r",
            boot_id="boot-1", session_id="s1", onset_mono_ns=1, raised_mono_ns=2, raised_utc="x", observation_ids=[1])
    else:
        asked(auto, "I smell gas")
    asked(auto, "Set the living room to 23")
    asked(auto, "Turn on the fan")
    assert wishes(auto) == ({}, {})


def test_staff_and_the_apps_own_notes_switch_nothing_with_auto(auto):
    air(auto, living=(25.5, 50.0))
    for who in ("dashboard", "event"):
        auto.ask("Set the living room to 23", asked_from=who)
    assert wishes(auto) == ({}, {})


def test_in_extreme_heat_a_fan_is_not_switched_on_by_itself(auto):
    air(auto, living=(42.0, 20.0))
    a = asked(auto, "Turn on the fan")
    assert wishes(auto)[1] == {} and keys(a) == ["switch:living-fan:on"]
