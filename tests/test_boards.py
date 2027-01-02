"""The virtual boards: what they send is always simulated, and stays on its own side of a home."""

import re
import json
import runpy

import pytest
from conftest import CONFIG, ROOT, History
from fastapi.testclient import TestClient

from copilot.api.app import create_app, create_building
from copilot.api.boards import Boards
from copilot.contracts import Origin
from copilot.edge.collector import Edge
from copilot.edge.outputs import Outputs
from copilot.policy import load_building, load_demo, load_inventory, load_scenarios
from copilot.sensors.drivers.board import board_copy
from copilot.store import ApiStore, home_db

TOPIC = "avexa-copilot/flat-101/full"


@pytest.fixture
def config():
    return load_building(CONFIG)


@pytest.fixture
def now():
    return [100.0]


@pytest.fixture
def lab(config, policy, clock, tmp_path, now):
    building = create_building(config, policy, [], tmp_path, clock, boards=True)
    yield Boards(config.meet, building, {(h, k): load_inventory(CONFIG / b.inventory, policy.lexicon)
                                         for h, c in config.homes.items() for k, b in c.boards.items()}, now=lambda: now[0])
    building.close()


@pytest.fixture
def side(policy, clock, tmp_path):
    """The board side of Flat 101, with its edge process driven by hand."""
    db = home_db("flat-101.full", tmp_path)
    e = Edge(board_copy(load_inventory(CONFIG / "inventory.board-flat.yaml", policy.lexicon), db), policy, db, clock=clock,
             outputs=Outputs([]))
    yield e
    e.store.close()


def send(lab, board="aaaa1111", topic=TOPIC, **readings):
    values = {k.replace("_", "."): v for k, v in readings.items()} or {"living.temp": 24.5}
    return lab.received(f"{topic}/readings", json.dumps({"board": board, "readings": values}).encode())


def stored(tmp_path, side="flat-101.full"):
    with ApiStore(home_db(side, tmp_path)) as s:
        return {k: v["value"] for k, v in s.remote_readings().items()}


def read(edge, clock):
    from copilot.edge.collector import Delivery
    for d in edge.inv.devices:
        driver = edge._drivers[d.device_id]
        driver._clock = clock
        edge.handle(Delivery(d.device_id, clock.mono_ns(), readings=driver.read()))
    edge.tick()


def test_a_reading_reaches_only_its_own_side(lab, tmp_path):
    assert send(lab, living_temp=31.0)
    assert stored(tmp_path) == {"living.temp": 31.0}
    assert stored(tmp_path, "flat-101") == stored(tmp_path, "flat-101.live") == stored(tmp_path, "flat-102.full") == {}


@pytest.mark.parametrize("payload", [
    b"", b"[]", b"{}", b'{"board":"aaaa1111","readings":{"living.temp":NaN}}', b'{"board":"aaaa1111","readings":{"living.temp":"x"}}',
    b'{"board":"aaaa1111","readings":{"other.temp":1}}', b'{"board":"A B","readings":{}}',
    b'{"board":"aaaa1111","readings":{"living.temp":1},"origin":"live"}', b" " * 5000])
def test_anyone_can_write_there_so_nonsense_is_dropped(lab, payload, tmp_path):
    assert not lab.received(f"{TOPIC}/readings", payload)
    assert not lab.received("avexa-copilot/nobody/full/readings", payload)
    assert stored(tmp_path) == {}


def test_the_newest_board_wins(lab, now, tmp_path):
    assert send(lab, "aaaa1111", living_temp=20.0)
    now[0] += 1
    assert send(lab, "bbbb2222", living_temp=30.0)
    now[0] += 1
    assert not send(lab, "aaaa1111", living_temp=20.0) and stored(tmp_path) == {"living.temp": 30.0}
    assert json.loads(lab.due()[0][1])["board"] == "bbbb2222"


def test_a_flood_is_dropped(lab, now):
    assert send(lab) and not send(lab)
    now[0] += 1
    assert send(lab)


def test_readings_are_simulated_and_a_silent_board_is_not_known(lab, side, clock, now):
    send(lab, living_temp=31.0, living_gas=0)
    read(side, clock)
    rows = side.store.recent("living.temp", clock.boot_id)
    assert rows[0].value == 31.0 and rows[0].origin is Origin.SIM
    clock.now_s += 60
    read(side, clock)
    assert side.store.recent("living.temp", clock.boot_id)[0].value is None


def test_a_board_gets_its_orders_and_keeps_its_state_during_a_gas_alert(lab, side, clock, now):
    link = lab.links[TOPIC]
    send(lab, living_temp=29.0, living_gas=0)
    read(side, clock)
    link.side.service.set_climate("living", 24)
    link.side.service.set_switch("living-fan", True)
    side.climate.step(side.store)
    topic, text = lab.due()[0]
    order = json.loads(text)
    assert topic == f"{TOPIC}/orders" and order["do"]["living-ac"] is True and order["do"]["living-fan"] is True
    assert order["shown"] is False and lab.due() == []        # said once, then again only after a while
    for _ in range(4):
        clock.now_s += 1
        now[0] += 1
        send(lab, living_temp=29.0, living_gas=1)
        read(side, clock)
    side.climate.step(side.store)
    order = json.loads(lab.due()[0][1])
    assert side.gas_alert() and order["do"]["living-ac"] is None and order["do"]["living-fan"] is None


def test_the_manager_chooses_a_board_and_it_is_never_called_live(lab, policy, clock, tmp_path, config):
    app = create_app(lab.building, policy, [], load_scenarios(CONFIG), clock, "test-passcode", demo=True, controls=load_demo(CONFIG))
    c = TestClient(app)
    c.post("/api/session", json={"passcode": "test-passcode"})
    h = History(home_db("flat-101.kit", tmp_path), load_inventory(CONFIG / "inventory.board-kit.yaml", policy.lexicon), clock)
    h.add("living.temp", 27.0)
    assert c.put("/api/building/mode", json={"mode": "kit", "homes": ["flat-101"]}).status_code == 200
    home = c.get("/tenant/flat-101/api/home").json()
    assert [r["label"] for r in home["rooms"]] == ["Living room"] and home["origin"] == "sim"
    seen = next(x for x in c.get("/api/building").json()["homes"] if x["home_id"] == "flat-101")
    assert seen["mode"] == "kit" and seen["modes"] == ["demo", "kit", "full", "live"] and set(seen["boards"]) == {"kit", "full"}
    assert c.post("/tenant/flat-101/api/home/demo", json={"event": "gas"}).status_code == 409     # the sliders do that
    h.store.close()


def test_without_boards_nobody_can_choose_one(config, policy, clock, tmp_path):
    building = create_building(config, policy, [], tmp_path, clock)
    home = building.homes["flat-101"]
    assert home.modes == ["demo", "live"]
    with pytest.raises(ValueError):
        home.choose("full")
    with home.base.open() as s:                   # chosen earlier, and the boards are gone now
        s.set_mode("full")
    assert home.mode == "demo"
    building.close()


def test_the_lab_files_match_the_config():
    files = runpy.run_path(str(ROOT / "lab" / "build.py"))["files"]()
    assert len(files) == 12
    for path, content in files.items():
        assert path.read_text(encoding="utf-8") == content, f"run: python lab/build.py ({path.name})"


def test_every_pin_is_used_once_and_every_wire_ends_somewhere():
    for path, content in runpy.run_path(str(ROOT / "lab" / "build.py"))["files"]().items():
        if path.suffix != ".json":
            continue
        board = json.loads(content)
        parts = {c["id"] for c in board["components"]}
        assert len(parts) == len(board["components"]), path
        assert all(w[end].split(":")[0] in parts for w in board["wires"] for end in ("fromRef", "toRef")), path
        shared = {"pi:P1", "pi:P2", "pi:P39"}                      # power and ground
        used = [w["fromRef"] for w in board["wires"] if w["fromRef"].startswith("pi:") and w["fromRef"] not in shared]
        assert not [p for p in set(used) if used.count(p) > (2 if p in ("pi:P12", "pi:P16") else 1)], path   # MQ-2: two resistors


def test_the_kit_board_has_only_what_we_own(policy):
    kit, real = (load_inventory(CONFIG / f, policy.lexicon) for f in ("inventory.board-kit.yaml", "inventory.yaml"))
    assert [c.measurand for c in kit.channels] == [*(c.measurand for c in real.channels), "sound_relative"]     # optional on the real one
    assert not kit.controls and not kit.switches


def test_a_connection_that_is_gone_or_dead_is_made_anew(lab, now, monkeypatch):
    made = []

    class Old:
        def loop_stop(self):
            pass

        def publish(self, topic, text):
            pass
    monkeypatch.setattr(lab, "_connect", lambda: made.append(1))
    lab._client, lab._lost_at, lab._heard_self = Old(), None, now[0]
    assert not lab.check()                       # connected, and it hears itself
    now[0] += 36
    assert lab.check() and len(made) == 1        # connected by name only
    lab._lost_at, lab._heard_self = now[0], now[0]
    assert not lab.check()                       # the library may still manage by itself
    now[0] += 21
    assert lab.check() and len(made) == 2


@pytest.mark.parametrize("question", ["How noisy is it?", "What is the noise level in the living room?", "How many decibels is it?", "What is the loudness?"])
def test_noise_is_a_number_only_where_a_real_sound_level_meter_is(policy, clock, tmp_path, question):
    from conftest import CONFIG, History

    from copilot.api.service import Service
    from copilot.policy import load_inventory

    said = {}
    for kind, reading in (("flat", 50), ("kit", 0)):
        h = History(str(tmp_path / f"{kind}.db"), load_inventory(CONFIG / f"inventory.board-{kind}.yaml", policy.lexicon), clock)
        for c in h.inv.channels:
            h.add(c.channel_id, {"air_temperature": 24.0, "relative_humidity": 50.0, "co2": 700.0, "pm25": 8.0, "sound_level_db": reading}.get(c.measurand, 0))
        s = Service(str(tmp_path / f"{kind}.db"), policy, [], clock)
        said[kind] = " ".join(c["text"] for c in s.resident_answer(s.ask(question, asked_from="monitor"))["claims"])
        s.close()
        h.store.close()
    assert "50 dBA" in said["flat"] and "safe" not in said["flat"]
    assert not re.search(r"\d", said["kit"])                       # the small sound sensor tells loud from quiet, never a number
