# The demo with our kit

| Device | Role | What runs on it |
|---|---|---|
| Raspberry Pi 4 (4 GB) with the touchscreen | Tenant 1, Flat 101, **real DHT11, MQ-2 gas sensor and buzzer** | Everything: sensors, alerts, web pages |
| Laptop | Admin dashboard, and our AI model | A browser, and `llama-server` |
| Phone 1 | Tenant 2, Flat 102, simulated sensors | A browser |
| Phone 2 | Tenant 3, Flat 201, simulated sensors | A browser |

All four must be on the **same Wi-Fi**. Many venue networks stop devices from reaching each other, so bring a phone hotspot or a small router. The connection is not encrypted.

**None of these steps has been tried on a real Pi yet.**

## Parts to take from the lab

| Part | How many | For |
|---|---|---|
| Raspberry Pi 4 with card, USB-C adaptor, 7 inch touchscreen | 1 | We have these |
| DHT11 module | 1, and 1 spare | Temperature and humidity |
| **MQ-2 gas sensor module** | 1 (the lab has only one) | Gas alert |
| **Buzzer on a small board with 3 pins** | 1 | Gas alert that works without a screen or network |
| Breadboard, jumper wires | 1, about 12 | |
| 10 kΩ resistors | 3 | Protect the Pi from the gas sensor's 5 V |

Nothing else on the list is needed.

## Wiring

![Wiring of the DHT11, MQ-2 and buzzer](wiring.png)

To print it, use [wiring.pdf](wiring.pdf). **Unplug the Pi first.** Pin 1 is at the memory card end of the header, on the row away from the board's edge.

| From | To |
|---|---|
| DHT11 `+` | Pin 1 (3.3 V) |
| DHT11 `out` | Pin 7 (GPIO 4) |
| DHT11 `-` | Pin 9 (ground) |
| MQ-2 `VCC` | Pin 2 (5 V) |
| MQ-2 `GND` | Pin 6 (ground) |
| MQ-2 `DO` | One 10 kΩ resistor, then pin 12 (GPIO 18) |
| Pin 12 (GPIO 18) | Two 10 kΩ resistors in a row, then pin 14 (ground) |
| MQ-2 `AO` | Nothing. The Pi cannot read it. |
| Buzzer `I/O` or `S` | Pin 13 (GPIO 27) |
| Buzzer `VCC` or `+` | Pin 17 (3.3 V) |
| Buzzer `GND` or `-` | Pin 25 (ground) |

- **Never connect the MQ-2's `DO` straight to the Pi.** It can carry 5 V, and more than 3.3 V damages the Pi. With a multimeter, check that the point between the resistors reads between 2 and 3.3 V in clean air before you connect it to pin 12.
- The labels and their order differ between boards. Go by the labels, not the position.
- A bare buzzer with two legs may draw more current than a Pi pin can give. Take one on a board.
- The MQ-2 gets hot. Keep it away from the DHT11, or the temperature reads too high.

The picture is made from `wiring.html`. After a change, print that page to PDF and save it as an image again.

## Get the gas sensor ready

1. **Power it for 48 hours,** once. Any 5 V supply will do. Start today: until this is done the app says that gas monitoring is unavailable, and no gas alert can sound.
2. In clean air, turn the small screw on the board until its second light just goes off, then a little further.
3. Once the setup below is done, record it on the Pi, with your own dates:

   ```bash
   COPILOT_HOMES_FILE=homes.kit.yaml .venv/bin/python -m copilot.edge --home flat-101 burn-in-done room.gas --method "48 h powered, from 2026-12-26"
   sudo systemctl restart copilot-edge@flat-101
   ```

4. Wait 5 minutes, then hold an alcohol wipe near the sensor, away from flames. The buzzer should start within a few seconds, and stop a minute after the air clears. **Never use lighter gas.**

If the buzzer sounds all the time with no alert on the screen, set `active_high: false` on the buzzer's line in `config/inventory.yaml`.

## Once, on the Pi

1. Wire the parts as above. If your DHT11 is on another pin, find its GPIO number in your own test script: `board.D4` means 4. It cannot be 18 or 27.
2. Stop your own script. Two programs cannot use the pin.
3. Get the project, then run the setup with that number:

   ```bash
   git clone -b feat/m0-foundation https://github.com/Nehagowda06/SIC.git && cd SIC
   bash deploy/setup.sh 4
   sudo reboot
   ```

4. The monitor opens full screen and asks for a code.

Did the sensor start? This must print a number such as `31700` (31.7 °C). An error now and then is normal:

```bash
cat /sys/bus/iio/devices/iio:device*/in_temp_input
```

If most readings fail, use shorter wires, seat the plugs firmly, and power the module from 3.3 V (pin 1), not 5 V. If they still fail, try the spare DHT11.

## Connect the screens

1. On the laptop, open `http://<the Pi's address>:8000/dashboard/`. The passcode is in `.env` on the Pi. `hostname -I` on the Pi prints its address.
2. Choose **Manager**, **Screens**, and make a code for each flat.
3. Type the Flat 101 code on the Pi's screen. Open `http://<the Pi's address>:8000/` on each phone and type its code.

A screen stays connected after a restart.

## Our AI model, on the laptop

```powershell
data\tools\llama\llama-server.exe -m data\models\copilot.gguf --host 0.0.0.0 --port 8081 -c 4096 --jinja --reasoning-budget 0
```

Allow it for private networks if Windows asks. In `.env` on the Pi, set `COPILOT_PROVIDER=own` and `OWN_LLM_URL=http://<the laptop's address>:8081/v1`, then `sudo systemctl restart copilot-api`. If the laptop is away, the built-in answers still work.

## If something is wrong

```bash
systemctl status 'copilot-*'
journalctl -u copilot-edge@flat-101 -n 50
```
