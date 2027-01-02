# Made by lab/build.py from config/. Change it there, not here.
import json
CONFIG = json.loads('''{"label": "Flat 201", "mode": "Virtual full scale", "broker": "broker.emqx.io", "topic": "avexa-copilot/flat-201/full", "devices": [{"bus": {"type": "dht", "pin": 4}, "channels": [{"id": "living.temp", "step": 0.1}, {"id": "living.rh", "step": 0.1}]}, {"bus": {"type": "dht", "pin": 17}, "channels": [{"id": "kitchen.temp", "step": 0.1}, {"id": "kitchen.rh", "step": 0.1}]}, {"bus": {"type": "dht", "pin": 27}, "channels": [{"id": "children.temp", "step": 0.1}, {"id": "children.rh", "step": 0.1}]}, {"bus": {"type": "dht", "pin": 22}, "channels": [{"id": "bedroom.temp", "step": 0.1}, {"id": "bedroom.rh", "step": 0.1}]}, {"bus": {"type": "dht", "pin": 5}, "channels": [{"id": "bathroom.temp", "step": 0.1}, {"id": "bathroom.rh", "step": 0.1}]}, {"bus": {"type": "knob", "adc": 0, "from": 400, "to": 5000, "start": 700}, "channels": [{"id": "living.co2", "step": 10.0}]}, {"bus": {"type": "knob", "adc": 1, "from": 400, "to": 5000, "start": 700}, "channels": [{"id": "children.co2", "step": 10.0}]}, {"bus": {"type": "knob", "adc": 2, "from": 400, "to": 5000, "start": 700}, "channels": [{"id": "bedroom.co2", "step": 10.0}]}, {"bus": {"type": "knob", "adc": 3, "from": 0, "to": 500, "start": 8}, "channels": [{"id": "living.pm25", "step": 1.0}]}, {"bus": {"type": "knob", "adc": 4, "from": 30, "to": 130, "start": 42}, "channels": [{"id": "living.noise", "step": 1.0}]}, {"bus": {"type": "gas", "pin": 18}, "channels": [{"id": "living.gas", "step": 1.0}]}, {"bus": {"type": "gas", "pin": 23}, "channels": [{"id": "kitchen.gas", "step": 1.0}]}], "relays": {"living-ac": 6, "bedroom-ac": 13, "living-fan": 19, "bathroom-exhaust": 26, "kitchen-exhaust": 12, "living-fresh-air": 16, "children-fresh-air": 20, "bedroom-fresh-air": 21}, "buzzer": 24, "button": 25, "screen": true}''')

# The program on every virtual board. lab/build.py puts CONFIG at the top and writes it to lab/<home>-<kind>/main.py.
# It runs on a simulated Raspberry Pi 4 at pyrasp.com, with the same libraries as a real one. It reads the parts, sends
# their values to the app, and does what the app says: switch the relays for the air conditioner and the fans.
#
# The buzzer never waits for the app: it follows the gas sensors here, also without internet.
import json
import time
import uuid

import paho.mqtt.client as mqtt
from adafruit_dht import DHT22
from gpiozero import MCP3008, Button, Buzzer, DigitalInputDevice, OutputDevice

BOARD = uuid.uuid4().hex[:8]     # new at every start
SEND_S, SHOW_S = 2, 1
SETTLE_S = 22                    # the MQ-2 has to warm up first. Until then its value is not known

# ------------------------------------------------------------------ the parts

sensors, gases, relays = [], {}, {}


def dht_reader(bus, channels):
    sensor = DHT22(bus["pin"])

    def read():
        try:
            pair = sensor.temperature, sensor.humidity
        except RuntimeError:         # about one read in twenty fails, as on a real Pi. Ask once more
            time.sleep(0.1)
            pair = sensor.temperature, sensor.humidity
        return {c["id"]: round(round(v / c["step"]) * c["step"], 1) for c, v in zip(channels, pair)}
    return read


def knob_reader(bus, channels):
    """A knob in place of a sensor the simulator does not have. The Pi cannot read a knob itself, the MCP3008 can."""
    knob, step = MCP3008(channel=bus["adc"]), channels[0]["step"]
    return lambda: {channels[0]["id"]: round((bus["from"] + knob.value * (bus["to"] - bus["from"])) / step) * step}


def sound_reader(bus, channels):
    """Loud or quiet, at any moment since the last look. The module has a level of its own, and no sound is kept."""
    part, heard = DigitalInputDevice(bus["pin"], pull_up=None, active_state=True), [False]
    part.when_activated = lambda: heard.__setitem__(0, True)

    def read():
        loud, heard[0] = heard[0] or bool(part.value), False
        return {channels[0]["id"]: int(loud)}
    return read


READERS = {"dht": dht_reader, "knob": knob_reader, "sound": sound_reader}

for device in CONFIG["devices"]:
    kind, channels = device["bus"]["type"], device["channels"]
    if kind == "gas":                # DO goes low above the level set on the part, as on the real module
        gases[channels[0]["id"]] = DigitalInputDevice(device["bus"]["pin"], pull_up=None, active_state=True)
    else:
        sensors.append((channels, READERS[kind](device["bus"], channels)))
for name, pin in CONFIG["relays"].items():
    relays[name] = OutputDevice(pin)
buzzer = Buzzer(CONFIG["buzzer"]) if CONFIG["buzzer"] else None
button = Button(CONFIG["button"]) if CONFIG["button"] else None
screen = None
if CONFIG["screen"]:
    from RPLCD.i2c import CharLCD
    screen = CharLCD("PCF8574", 0x27, cols=16, rows=2)

# ------------------------------------------------------------------ the app

named = shown = replaced = False


def connected(client, userdata, flags, reason, properties):
    client.subscribe(CONFIG["topic"] + "/orders")
    print("Sending to the app. To change a value: click a sensor, then move its slider.")


def ordered(client, userdata, message):
    global named, shown, replaced
    order = json.loads(message.payload)
    if order["board"] != BOARD:
        replaced = replaced or named    # before our first message arrives, orders still name the board before us
        return
    if not named or shown != order["shown"]:
        print("The app hears this Raspberry Pi." if order["shown"] else
              f"The app hears this Raspberry Pi. To see it, choose {CONFIG['mode']} for {CONFIG['label']} on the dashboard.")
    named, shown = True, order["shown"]
    for name, on in order["do"].items():
        if on is not None and name in relays and relays[name].value != on:      # null: leave it as it is
            relays[name].value = on
            print(name, "on" if on else "off")


def connect():
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="avexa-" + BOARD)
    c.on_connect, c.on_message = connected, ordered
    c.connect(CONFIG["broker"], 1883, keepalive=60)
    c.loop_start()
    return c


# ------------------------------------------------------------------ the work

gas_now, quiet, sounding = {}, False, False


def listen_to_gas():
    """True when something changed. The buzzer sounds until the gas is gone, or until the button is pressed."""
    global quiet, sounding
    warm = time.monotonic() - started > SETTLE_S
    now = {cid: (0 if part.value else 1) if warm else None for cid, part in gases.items()}
    changed = now != gas_now
    if changed:
        quiet = False
        gas_now.update(now)
        print("Gas or smoke:", ", ".join(f"{c} {'warming up' if v is None else 'HIGH' if v else 'low'}" for c, v in now.items()))
    if button and button.is_pressed:
        quiet = True
    loud = any(now.values()) and not quiet
    if buzzer and loud != sounding:
        sounding = loud
        buzzer.beep(0.3, 0.3) if loud else buzzer.off()
    return changed


def read_all():
    values = dict(gas_now)
    for channels, read in sensors:
        try:
            values.update(read())
        except Exception as e:           # one part that fails must not hide the others
            print(channels[0]["id"], "failed:", e)
            values.update({c["id"]: None for c in channels})
    return values


def draw(values):
    if not screen:
        return
    t, h = (values.get(c["id"]) for c in CONFIG["devices"][0]["channels"])
    loud = next((values.get(c["id"]) for d in CONFIG["devices"] if d["bus"]["type"] == "sound" for c in d["channels"]), None)
    calm = f"{sum(bool(r.value) for r in relays.values())} switched on" if relays else "It is loud" if loud else "It is quiet"
    for row, text in enumerate((f"{t}C {h}%", "GAS OR SMOKE!" if any(gas_now.values()) else calm)):
        screen.cursor_pos = (row, 0)
        screen.write_string(text[:16].ljust(16))


def main():
    client, sent, drawn, values = None, -SEND_S, 0, {}
    print(f"{CONFIG['label']}, {CONFIG['mode']}. Raspberry Pi {BOARD}")
    while True:
        changed, now = listen_to_gas(), time.monotonic()
        if replaced and client:
            print("Somebody started a newer copy of this board, so this one stops sending. Press Run again to take over.")
            client.loop_stop()
            client.disconnect()
            client = None
        try:
            if client is None and not replaced:
                client = connect()
            if client and (changed or now - sent >= SEND_S):
                values = values | gas_now if changed and values else read_all()       # gas does not wait for the rest
                client.publish(CONFIG["topic"] + "/readings", json.dumps({"board": BOARD, "readings": values}))
                sent = now
            if now - drawn >= SHOW_S:
                draw(values)
                drawn = now
        except PermissionError:
            print("Press Allow, so that this Raspberry Pi can reach the app. Then press Run again. The buzzer works without it.")
            globals()["replaced"] = True
        except (OSError, RuntimeError) as e:
            print("No connection:", e, "- trying again")
            client = None
            time.sleep(3)
        time.sleep(0.05)


started = time.monotonic()
main()
