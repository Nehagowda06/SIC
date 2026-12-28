# Virtual boards

Each home has two simulated **Raspberry Pi 4** boards in a web page, on [PyRasp](https://pyrasp.com/lab). Anyone can open one, move its sliders and watch our app react. The readings are made up, so the app always labels them as simulated.

| Board | What it has |
|---|---|
| **Virtual kit** | Only the parts we own: one DHT11 and one MQ-2, wired as in [deploy/README.md](../deploy/README.md) |
| **Virtual full scale** | The best version of this system we would build |

The links are in the [main README](../README.md#virtual-raspberry-pi-boards).

## Try one

1. Open the dashboard, **Where readings come from**, and choose **Virtual kit** or **Virtual full scale** for that home.
2. Press **Open** next to it, then **Fork to edit**: the link is read-only, so this makes your own copy. Then press **Run**. The first run downloads about 14 MB. Use a computer, because a small screen hides the board.
3. PyRasp asks if the board may reach `broker.emqx.io`. Press **Allow**: this is how it reaches the app.
4. Click a sensor and drag its slider. The tenant's screen follows, slowly, because the simulated sensors warm up as slowly as real ones. The slider may jump back while the board runs, but the new value counts.
5. Drag the gas slider of an MQ-2 a little to the right. The board's own buzzer sounds and the app shows the alert. The buzzer needs neither the app nor the internet.
6. On the full scale board, ask on the tenant's screen what to do about the heat, and say yes to the offer. The relay on the board clicks.

If it prints "No connection", wait: the public server is sometimes busy, and the board tries again by itself.

Leave the page open while you use it. If two people run the same board, the app listens to the newest one, and the older one says so.

## Full scale: what is on it, and why

| Part | Why |
|---|---|
| DHT22 in every room | Temperature and humidity. More accurate than the DHT11. |
| CO₂ (SCD41) where people sit and sleep | The only honest way to say that a room needs fresh air |
| Particles (PMS5003) in the living room | Smoke and dust |
| MQ-2 in the kitchen and one more room | Gas or smoke, type unknown |
| Relays | Air conditioner, fans, fresh air. Each is switched only after a person says yes. |
| Buzzer, quiet button, small display | An alarm in the home that needs nothing else |

## What stands in for what

The simulator does not have every part. A DHT22 stands in for the DHT11, and its values are rounded to whole numbers. A knob, read through an MCP3008, stands in for each SCD41 and PMS5003.

## How it is made

`config/inventory.board-*.yaml` says which sensor is on which pin. `python lab/build.py` turns that into one folder for each board:

- `board.raspsim.json`: the board. In PyRasp, open **Projects**, then **Import file**.
- `main.py`: its program, from [program.py](program.py). It uses the usual Raspberry Pi libraries: `gpiozero`, `adafruit_dht` and `paho-mqtt`.

A board sends its readings through a public MQTT server that anyone can write to. The app accepts only known sensors and plain numbers there, and never treats them as real. Real sensors use another way, with a token.
