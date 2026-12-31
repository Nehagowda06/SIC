# Run it on the Raspberry Pi

| Device | Role | What runs on it |
|---|---|---|
| Raspberry Pi 4 | Flat 101, with a **real DHT11 and MQ-2 gas sensor** | Everything: sensors, alerts, web pages |
| Laptop | Manager's dashboard, and our AI model if you use it | A browser, and `llama-server` |
| Any phone or browser | A tenant's screen, for the real flat or for a simulated one (Flat 102, Flat 201) | A browser |

All of them must be on the **same Wi-Fi**. Many venue networks stop devices from reaching each other, so bring a phone hotspot. The connection is not encrypted.

**None of these steps has been tried on a real Pi yet.**

## Parts

| Part | How many | For |
|---|---|---|
| Raspberry Pi 4, its USB-C power adaptor, a microSD card | 1 each | |
| Card reader | 1 | To write the card from a laptop |
| DHT11 module, 3 pins | 1 | Temperature and humidity |
| MQ-2 gas sensor module | 1 | Gas alert |
| Breadboard | 1 | |
| 10 kΩ resistors | 3 | Protect the Pi from the gas sensor's 5 V |
| Jumper wires | 5 female to female, 3 male to female | |

**Optional. We do not have these, and everything else works without them:**

- **A screen.** The Pi 4 sends its picture only through micro HDMI, never through USB-C. Without an HDMI cable, use a phone or a laptop as the screen.
- **A buzzer** on a small board with 3 pins (3 more female to female wires). Without one, plug a small speaker into the Pi's headphone jack. With neither, a gas alert shows on the web pages but makes no sound, so it then depends on the web server.

A board with a small silver can and the pins `AO DO GND VCC` is a **sound sensor**. It listens and cannot make a sound, so it is not a buzzer. It can be added as a sensor, see below.

## Wiring

![Wiring of the DHT11, MQ-2 and buzzer](wiring.png)

No buzzer? Leave out its three wires.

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

- **Optional: the sound sensor** (the board with the silver can). `VCC` or `+` to pin 17 (3.3 V, **never 5 V**), `GND` to pin 20, `DO` to pin 16 (GPIO 23). Then remove the `#` before `sound-1` and the lines below it in `config/inventory.yaml`. It only tells loud from quiet, and records nothing. We have not tried it.
- **Never connect the MQ-2's `DO` straight to the Pi.** It can carry 5 V, and more than 3.3 V damages the Pi. With three equal 10 kΩ resistors as shown, the Pi gets at most about 3.4 V. Check that all three have the same colour bands (brown, black, orange; or brown, black, black, red, brown). If you have a multimeter, check that the point between the resistors reads between 2 and 3.4 V in clean air before you connect it to pin 12.
- The labels and their order differ between boards. Go by the labels, not the position.
- A bare buzzer with two legs may draw more current than a Pi pin can give. Take one on a board.
- The MQ-2 gets hot. Keep it away from the DHT11, or the temperature reads too high.

The picture is made from `wiring.html`. After a change, print that page to PDF and save it as an image again.

## Get the gas sensor ready

1. **Power it for 48 hours,** once. Any 5 V supply will do. Start today: until this is done the app says that gas monitoring is unavailable, and no gas alert can sound.
2. In clean air, turn the small screw on the board until its second light just goes off, then a little further.
3. Once the setup below is done, record it on the Pi, with your own dates:

   ```bash
   COPILOT_HOMES_FILE=homes.kit.yaml .venv/bin/python -m copilot.edge --home flat-101.live burn-in-done room.gas --method "48 h powered, from 2026-12-26"
   sudo systemctl restart copilot-edge@flat-101.live
   ```

4. Wait 5 minutes, then hold an alcohol wipe near the sensor, away from flames. The alert should come within a few seconds. Its sound should stop a minute after the air clears. **Never use lighter gas.**

If the buzzer sounds all the time with no alert on the screen, set `active_high: false` on the buzzer's line in `config/inventory.yaml`.

## Prepare the memory card, without a screen

**This erases the card.** Copy anything you need from it first.

1. On a laptop, install [Raspberry Pi Imager](https://www.raspberrypi.com/software/) and put the card in the reader.
2. Choose **Raspberry Pi 4**, then **Raspberry Pi OS Lite (64-bit)**, then the card.
3. In the customisation step, set the hostname to `copilot`, a user name and password, **your Wi-Fi's name and password**, and turn on **SSH**.
4. Write the card, put it in the Pi, and plug in the Pi. The first start takes a few minutes.
5. On the laptop, on the same Wi-Fi, open PowerShell:

   ```powershell
   ssh YOUR_USER_NAME@copilot.local
   ```

   If the name is not found, look up the Pi's address in your router or hotspot and use that instead.

## Once, on the Pi

1. Wire the parts as above. If your DHT11 is on another pin, find its GPIO number in your own test script: `board.D4` means 4. It cannot be 18 or 27.
2. Stop your own script. Two programs cannot use the pin.
3. Get the project, then run the setup with that number:

   ```bash
   sudo apt update && sudo apt install -y git python3-venv
   git clone https://github.com/Nehagowda06/SIC.git && cd SIC
   bash deploy/setup.sh 4
   sudo reboot
   ```

4. Open the pages from the laptop, as below. With a screen and the desktop version of the system, the monitor also opens full screen on the Pi.

Did the sensor start? This must print a number such as `31700` (31.7 °C). An error now and then is normal:

```bash
cat /sys/bus/iio/devices/iio:device*/in_temp_input
```

If most readings fail, use shorter wires, seat the plugs firmly, and power the module from 3.3 V (pin 1), not 5 V. If they still fail, try the spare DHT11.

## Connect the screens

1. On the laptop, open `http://<the Pi's address>:8000/dashboard/`. The passcode is in `.env` on the Pi. `hostname -I` on the Pi prints its address.
2. Choose **Manager**, **Modes**, and choose **Real sensors** for **Flat 101**. Every home starts on the on-screen demo.
3. Choose **Tenants**, and make a code for each flat.
4. Open `http://<the Pi's address>:8000/` on each phone or browser and type the code of its flat. Only Flat 101 has real sensors.

A screen stays connected after a restart.

## Send live readings to the online dashboard

Then the online screens of Flat 101 show the real sensors, from anywhere. The Pi only sends readings out. Nobody can reach the Pi from there, and its own alarm keeps working without internet.

1. On Render, open the service, then **Environment**, and copy the value of `COPILOT_RELAY_TOKEN`.
2. On the Pi, add both lines to `.env`:

   ```bash
   COPILOT_ONLINE=https://THE-ADDRESS-OF-THE-DEMO
   COPILOT_RELAY_TOKEN=THE-VALUE-YOU-COPIED
   ```

3. Run `bash deploy/setup.sh 4` again, then `sudo reboot`.
4. On the online dashboard, open **Modes** and choose **Real sensors** for Flat 101. It takes up to a minute.

Two homes on Live need two Pis with their own sensors. On the second Pi, add `--as flat-102` after `--home flat-101` in `deploy/copilot-relay.service` before you run the setup. **Anyone with the online link can see these readings.**

## Our AI model, on the laptop

```powershell
data\tools\llama\llama-server.exe -m data\models\copilot.gguf --host 0.0.0.0 --port 8081 -c 4096 --jinja --reasoning-budget 0
```

Allow it for private networks if Windows asks. In `.env` on the Pi, set `COPILOT_PROVIDER=own` and `OWN_LLM_URL=http://<the laptop's address>:8081/v1`, then `sudo systemctl restart copilot-api`. If the laptop is away, the built-in answers still work.

## Spoken questions, on the laptop (optional)

This adds a microphone button. The sound stays on this machine and is not kept. The speech model needs about 660 MB on disk and 0.8 GB of memory. We have not tried it on the Pi.

```
pip install -e ".[voice]"
python -m copilot.api.voice get
```

Then start the app again. A browser allows the microphone only on the laptop itself (`localhost`) or over https. On a phone with a plain `http` address, the button opens the phone's own recorder instead.

## Plans of the building, on the laptop (optional)

This lets staff add a building model (IFC) or a picture of a floor plan on the page Plans. We have not tried it on the Pi.

```
pip install -e ".[plans]"
```

Then start the app again.

## Read a controller or a meter of the building (optional)

Many room controllers speak **BACnet**, and many electricity meters speak **Modbus**. The app can read both. It has no command to change anything in them. **We have not connected a real device yet,** only practice ones ([lab/README.md](../lab/README.md)).

1. Ask the person who looks after the device if you may read it, for its address, and for its list of points or registers.
2. Look at what it offers. This only reads:

   ```bash
   .venv/bin/python -m copilot.sensors.look bacnet 192.168.1.60
   .venv/bin/python -m copilot.sensors.look modbus 192.168.1.50 --table input --from 0 --count 20
   ```

3. Copy the entries `studio-controller` and `studio-meter` from `config/inventory.network-studio.yaml` into your inventory. Write `driver: bacnet` or `driver: modbus` instead of the `practice_` ones, the real address, and your own points.
4. **Compare the first readings with the display of the device.** Modbus does not say which unit a number has, so a wrong entry gives a wrong value that looks right.

- Only addresses inside a building are accepted, as numbers.
- A gas or smoke sensor may not come this way. Wire it to the Pi, so its alarm needs no network.
- A meter with two screw terminals (RS485) needs a USB adapter and `pip install -e ".[serial]"`. Use `bus: {serial: /dev/ttyUSB0, baud: 9600, unit: 1}`. Mains wiring is work for an electrician.
- BACnet and Modbus have no passwords. Keep these devices in a network that guests cannot use.

## If something is wrong

```bash
systemctl status 'copilot-*'
journalctl -u copilot-edge@flat-101.live -n 50
```
