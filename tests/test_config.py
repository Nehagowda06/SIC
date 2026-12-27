import pytest
import yaml
from conftest import CONFIG

from copilot.contracts import Inventory
from copilot.policy import ConfigError, check_inventory, load_building, load_inventory, load_scenarios


def device(**kw):
    ch = dict(channel_id="x.gas", measurand="gas_response_ratio", unit="ratio", range=[0, 5], resolution=0.01,
              may_claim=["gas_response_ratio"], hazard=True, alarm=dict(direction="below", trigger=0.6, clear=0.8))
    ch.update(kw.pop("channel", {}))
    return dict(device_id="d", model="MQ-2", driver="sim", zone_id="z", interval_s=1, channels=[ch]) | kw


def inventory(dev, **kw):
    return Inventory.model_validate(dict(
        site_id="s", emergency_number="112", zones={"z": {"label": "Room"}}, outputs=[{"kind": "console"}],
        devices=[dev], **kw))


def test_every_home_has_at_least_one_scenario_and_the_first_has_all(policy):
    homes = load_building(CONFIG).homes
    scenarios = load_scenarios(CONFIG).values()
    fits = {h: [all(i.target(load_inventory(CONFIG / cfg.inventory, policy.lexicon)) for i in s.injections)
                for s in scenarios] for h, cfg in homes.items()}
    assert all(any(f) for f in fits.values())
    assert all(fits["flat-101"])


def test_emergency_number_is_required():
    data = yaml.safe_load((CONFIG / "inventory.sim.yaml").read_text(encoding="utf-8"))
    del data["emergency_number"]
    with pytest.raises(ValueError, match="emergency_number"):
        Inventory.model_validate(data)


def test_a_typo_in_yaml_is_refused():
    with pytest.raises(ValueError, match="hazzard"):
        inventory(device(channel={"hazzard": True}))


def test_a_hazard_channel_needs_thresholds():
    with pytest.raises(ValueError, match="alarm"):
        inventory(device(channel={"alarm": None}))


def test_no_mq_sensor_is_selective():
    with pytest.raises(ValueError, match="selective"):
        inventory(device(channel={"selective": True}))


@pytest.mark.parametrize("model, claim, message", [
    ("MQ-135", "co2", "does not measure it"),
    ("MQ-7", "carbon_monoxide", "does not measure it"),
    ("SGP30", "co2", "does not measure it"),
    ("CCS811", "co2", "does not measure it"),
    ("SCD41", "co2", "selective"),              # right sensor, but not declared selective and calibrated
    ("MQ-2", "gas_identity", "not allowed for any sensor"),
    ("DHT22", "safety_verdict", "not allowed for any sensor"),
    ("DHT22", "heat_index", "not allowed for any sensor"),
    ("DHT22", "unicorns", "not in lexicon.yaml"),
])
def test_sensors_cannot_claim_too_much(policy, model, claim, message):
    inv = inventory(device(model=model, channel={"may_claim": [claim]}))
    with pytest.raises(ConfigError, match=message):
        check_inventory(inv, policy.lexicon)


def test_a_real_co2_sensor_may_claim_co2(policy):
    dev = device(model="SCD41", channel=dict(
        measurand="co2", unit="ppm", may_claim=["co2"], hazard=False, alarm=None, selective=True, calibration="factory"))
    check_inventory(inventory(dev), policy.lexicon)


def test_only_the_live_side_of_the_kits_first_home_is_real(policy, monkeypatch):
    from copilot.contracts import Origin
    from copilot.policy import load_building
    from copilot.sensors.registry import origin_of
    monkeypatch.setenv("COPILOT_HOMES_FILE", "homes.kit.yaml")
    homes = load_building(CONFIG).homes
    origins = lambda file: {origin_of(d.driver) for d in load_inventory(CONFIG / file, policy.lexicon).devices}  # noqa: E731
    assert all(origins(h.inventory) == {Origin.SIM} for h in homes.values())
    assert {k: origins(h.live) for k, h in homes.items() if h.live} == {"flat-101": {Origin.LIVE}}


def test_the_kits_gas_sensor_alerts_on_a_lost_wire_and_answers_by_its_own_name(policy):
    from copilot.evidence.router import route
    kit = load_inventory(CONFIG / "inventory.yaml", policy.lexicon)
    device, gas = next((d, c) for d in kit.devices for c in d.channels if c.hazard)
    assert device.options["active_high"] is False       # 0 V on the pin, as with a lost wire, reads as 1
    assert gas.alarm.past_trigger(1) and gas.alarm.past_clear(0) and not gas.alarm.past_trigger(0)
    assert len({d.bus["pin"] for d in kit.devices} | {o.pin for o in kit.outputs if o.pin}) == 3
    r = route("What does the gas sensor show?", kit, policy.lexicon)
    assert (r.quantities, r.abstain_on) == (["gas_threshold_output"], [])
    sim = load_inventory(CONFIG / "inventory.sim.yaml", policy.lexicon)
    r = route("What does the gas sensor show?", sim, policy.lexicon)
    assert (r.quantities, r.abstain_on) == (["gas_response_ratio"], [])


def test_setup_changes_only_the_temperature_sensors_pin():
    """Both sensors have a line that starts the same way."""
    script = (CONFIG.parent / "deploy" / "setup.sh").read_text(encoding="utf-8")
    assert "/driver: dht/,/bus:/ s/" in script and "'.[pi]'" in script
