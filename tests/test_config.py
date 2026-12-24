import pytest
import yaml
from conftest import CONFIG

from copilot.contracts import Inventory
from copilot.policy import ConfigError, check_inventory, load_scenarios


def device(**kw):
    ch = dict(channel_id="x.gas", measurand="gas_response_ratio", unit="ratio", range=[0, 5], resolution=0.01,
              may_claim=["gas_response_ratio"], hazard=True, alarm=dict(direction="below", trigger=0.6, clear=0.8))
    ch.update(kw.pop("channel", {}))
    return dict(device_id="d", model="MQ-2", driver="sim", zone_id="z", interval_s=1, channels=[ch]) | kw


def inventory(dev, **kw):
    return Inventory.model_validate(dict(
        site_id="s", emergency_number="112", zones={"z": {"label": "Room"}}, outputs=[{"kind": "console"}],
        devices=[dev], **kw))


def test_scenarios_only_touch_known_channels(inv):
    for s in load_scenarios(CONFIG).values():
        for i in s.injections:
            inv.channel(i.channel_id)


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
