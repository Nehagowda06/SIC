# Virtual boards

Each home has two virtual **Raspberry Pi 4** boards in a web page, on [PyRasp](https://pyrasp.com/lab). Anyone can open one, move its sliders and watch our app react. The app labels them as Prototype.

| Board | What it has |
|---|---|
| **Virtual kit** | The parts we own, on a breadboard, wired as in [deploy/README.md](../deploy/README.md) |
| **Virtual full scale** | The best version of this system we would build |

The links are in the [main README](../README.md#the-four-modes).

## Try one

1. Open the dashboard, **Modes**, and choose **Virtual kit** or **Virtual full scale** for that home.
2. Press **Open** next to it, then **Fork to edit**: the link is read-only, so this makes your own copy. Then press **Run**. The first run downloads about 14 MB. Use a computer, because a small screen hides the board.
3. PyRasp asks if the board may reach `broker.emqx.io`. Press **Allow**: this is how it reaches the app.
4. Click a sensor and drag its slider. The tenant's screen follows, slowly, because the virtual sensors warm up as slowly as real ones. The slider may jump back while the board runs, but the new value counts.
5. Drag the gas slider of an MQ-2 a little to the right. The board's own buzzer sounds and the app shows the alert. The buzzer needs neither the app nor the internet.
6. On the full scale board, ask on the tenant's screen what to do about the heat, and say yes to the offer. The relay on the board clicks.

If it prints "No connection", wait: the public server is sometimes busy, and the board tries again by itself.

Leave the page open while you use it. If two people run the same board, the app listens to the newest one, and the older one says so.

## Kit: our parts, one by one

| Part we own | On the board |
|---|---|
| Raspberry Pi 4, with its memory card | The Raspberry Pi |
| DHT11 | A DHT22 stands in. Its values are rounded to whole numbers, as a DHT11 is no better. |
| MQ-2 gas sensor | The same part |
| Sound sensor (the board with a small silver can) | The same part. It only tells loud from quiet, and records nothing. |
| Three 10 kΩ resistors | The same, in holes 20 to 29. They bring the MQ-2's 5 V down to what the Pi can take. |
| Breadboard and jumper wires | The same |
| 7 inch touchscreen | A small display stands in, because PyRasp has no HDMI screen. The home's web page is what the real one shows. |
| Power adaptor, card reader, USB-C and micro USB cables | Not drawn. They power the Pi, write the card, and connect the screen's touch. |

## Full scale: what is on it, and why

| Part | Why |
|---|---|
| DHT22 in every room | Temperature and humidity. More accurate than the DHT11. |
| CO₂ (SCD41) where people sit and sleep | The only honest way to say that a room needs fresh air |
| Particles (PMS5003) in the living room | Smoke and dust |
| Sound level meter (SEN0232) in the living room | Noise in dBA. It sends a number only, no sound |
| MQ-2 in the kitchen and one more room | Gas or smoke, type unknown |
| Relays | Air conditioner, fans, fresh air. Each is switched only after a person says yes. |
| Buzzer, quiet button, small display | An alarm in the home that needs nothing else |

## What stands in for what

The simulator does not have every part. On the full scale board, a knob, read through an MCP3008, stands in for each SCD41, PMS5003 and SEN0232.

## Practice devices for BACnet and Modbus

[devices.py](devices.py) is something else: a room controller that speaks BACnet and an electricity meter that speaks Modbus, both as programs on your own computer. They speak the real protocols through libraries that others wrote, and the app labels their values as Prototype.

```powershell
pip install -e ".[dev]"
python lab/devices.py
```

In a second window:

```powershell
$env:COPILOT_HOMES_FILE = "homes.network.yaml"
python -m copilot.dev up --homes
```

Flat 102 then reads both devices. Start `devices.py --fault sensor` or `--fault by-hand` instead, and watch the pages Faults and Work.

## How it is made

`config/inventory.board-*.yaml` says which sensor is on which pin. [route.py](route.py) finds a way for every wire: around the parts, beside other wires and not on top of them, and crossing only at right angles. `python lab/build.py` turns that into one folder for each board:

- `board.raspsim.json`: the board. In PyRasp, open **Projects**, then **Import file**.
- `main.py`: its program, from [program.py](program.py). It uses the usual Raspberry Pi libraries: `gpiozero`, `adafruit_dht` and `paho-mqtt`.

A board sends its readings through a public MQTT server that anyone can write to. The app accepts only known sensors and plain numbers there, and never treats them as real. Real sensors use another way, with a token.
