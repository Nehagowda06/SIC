# Indoor Climate and Safety Copilot

**A copilot for homes that checks every answer against the sensors, says how sure it is, and says so when it cannot know.**

Team **AVEXA** · Samsung Innovation Campus Hackathon · *GenAI-Powered Multimodal Indoor Ambient Climate & Building Safety Copilot*

## Watch it work

[![The virtual full-scale board beside the tenant's screen. Click to watch.](docs/demo.jpg)](https://cdn.jsdelivr.net/gh/Nehagowda06/SIC@952f6a53c962d8e09dccd407f725dbd5c243f6ce/docs/demo-part-2.mp4)

The whole app, with subtitles and without sound. Long waits are cut out.

| Watch | Length | What you see |
|---|---|---|
| ▶ **[Part 1: tenants and manager](https://cdn.jsdelivr.net/gh/Nehagowda06/SIC@952f6a53c962d8e09dccd407f725dbd5c243f6ce/docs/demo-part-1.mp4)** | 6 min | 0:06 tenant's screen · 0:52 change the home, get advice · 1:54 honest answers · 2:47 gas alert · 3:24 messages · 3:58 Auto and the dark screen · 4:29 three tenants · 4:48 manager's dashboard · 5:25 the four modes |
| ▶ **[Part 2: virtual Raspberry Pi labs](https://cdn.jsdelivr.net/gh/Nehagowda06/SIC@952f6a53c962d8e09dccd407f725dbd5c243f6ce/docs/demo-part-2.mp4)** | 6 min | 0:00 virtual kit: move a sensor and see it on both screens · 2:47 virtual full scale: CO₂, advice, and a relay that switches after a yes |
| ▶ **[Part 3: engineer and KPIs](https://cdn.jsdelivr.net/gh/Nehagowda06/SIC@952f6a53c962d8e09dccd407f725dbd5c243f6ce/docs/demo-part-3.mp4)** | 3 min | 0:00 real sensors, waiting for a Raspberry Pi · 0:21 engineer's dashboard · 2:46 KPIs |

The parts play in your browser. They are also in [docs](docs), and there is [one video to download](https://github.com/Nehagowda06/SIC/raw/feat/m0-foundation/docs/demo.mp4) (15 minutes, 27 MB).

## Prototype: try and simulate it in 4 different modes

| Mode | What you do |
|---|---|
| **[1. On-screen demo](#1-on-screen-demo)** | Press buttons on a tenant's screen. Nothing to set up. |
| **[2. Virtual kit](#2-virtual-kit)** | Move the sensors of a virtual Raspberry Pi with the parts we own. |
| **[3. Virtual full scale](#3-virtual-full-scale)** | The same with the best version we would build. |
| **[4. Real sensors](#4-real-sensors)** | Connect the Raspberry Pi and its sensors. |

## Open everything from here

| | Flat 101 | Flat 102 | Flat 201 |
|---|---|---|---|
| 🏠 **Tenant's screen** (change the temperature, start a gas alert) | [Open](https://avexa-copilot.onrender.com/tenant/flat-101/) | [Open](https://avexa-copilot.onrender.com/tenant/flat-102/) | [Open](https://avexa-copilot.onrender.com/tenant/flat-201/) |
| 🔌 **Virtual kit lab** (a Raspberry Pi with our own parts) | [Open](https://pyrasp.com/lab/share/uXRiHQajrOZ3) | [Open](https://pyrasp.com/lab/share/9QO5L9YQKelh) | [Open](https://pyrasp.com/lab/share/ScRv4cNraPyt) |
| 🏗️ **Virtual full-scale lab** (the best version we would build) | [Open](https://pyrasp.com/lab/share/RzQZppKnf7Dx) | [Open](https://pyrasp.com/lab/share/vEmhHWCTDa6Q) | [Open](https://pyrasp.com/lab/share/ejELncR4P0VF) |

| For everyone | |
|---|---|
| 🧭 **Dashboard** for the manager and the engineer | [Open](https://avexa-copilot.onrender.com/dashboard/). The passcode is on its sign-in page. |
| 🎛️ **Choose a mode** for each home | [Dashboard, Modes](https://avexa-copilot.onrender.com/dashboard/#modes) |
| 🔧 **Connect real hardware** | [Short version](#4-real-sensors), [full guide with the wiring picture](deploy/README.md) |
| 📊 **All KPIs, how to explore them, and what our models were tested on** | [KPIS.md](KPIS.md) |

*The demo sleeps when nobody uses it. The first visit can take a minute.*

![A tenant's home in 3D, with an answer to "The living room is too hot. What should I do?"](docs/ask.jpg)

## The problem

> Modern smart homes and multi-tenant commercial residential buildings are equipped with numerous environmental sensors (temperature, humidity, air quality, gas, ambient noise). However, existing systems rely on rigid, hardcoded rule sets (e.g., if Temp > 26, turn on AC), which fail to provide holistic indoor comfort, cannot explain anomaly trends to occupants, and struggle to coordinate complex indoor climate variables.
>
> Participants must build a Multimodal GenAI Smart Building Copilot. A Raspberry Pi node continuously monitors indoor environmental parameters and captures ambient room conditions. When indoor conditions deteriorate (e.g., stuffiness, potential gas leakage, combined heat-humidity discomfort) or when requested by the occupant, the system sends structured telemetry to a Multimodal Generative AI model to produce natural language environmental explanations, personalized AC/HVAC/ventilation control recommendations, and instant emergency hazard summaries.

| They asked for | What we built |
|---|---|
| Multi-sensor telemetry | Temperature, humidity, gas and sound on a Raspberry Pi. CO₂, fine dust and noise in dBA on the full-scale board. |
| GenAI pipeline | Sensor evidence → our own fine-tuned language model → 13 checks → only then the screen |
| Building management and copilot UI | A 3D screen for each tenant, one dashboard for all homes |
| KPIs: contextual relevance, structured output, edge response, others for a bonus | [All three, and 22 more](#kpis) |

## What makes it different

- **Every statement is checked.** The model's answer passes 13 checks before anyone sees it. None of our 60 attack texts gets through.
- **It says how sure it is.** A neural network that we trained from nothing gives each reading a likely range.
- **It says "I cannot know".** Ask for CO₂ without a CO₂ sensor, and it tells you so.
- **The gas alarm needs no AI and no internet.** It sounds about 0.2 seconds after the first high reading.
- **Auto, with permission.** The tenant turns it on in the settings. From then on it keeps temperature, humidity and fans in their range without asking each time. It still asks for anything outside that range, and checks that the room really follows.
- **One dashboard, many homes.** Tested with 25 homes on one laptop.

![Gas alert on a tenant's screen: three fixed safety steps](docs/gas-alert.jpg)

## The four modes

**Prototype: try and simulate it in 4 different modes.** Each home runs in one of them. Choose them on the dashboard, under **[Modes](https://avexa-copilot.onrender.com/dashboard/#modes)**.

![The Modes page](docs/modes.jpg)

### 1. On-screen demo

**The quickest way to try it.** Nothing to set up. Open a tenant's screen: [Flat 101](https://avexa-copilot.onrender.com/tenant/flat-101/), [Flat 102](https://avexa-copilot.onrender.com/tenant/flat-102/), [Flat 201](https://avexa-copilot.onrender.com/tenant/flat-201/).

![On-screen demo: buttons for temperature, humidity, a gas alert and a failing sensor](docs/mode-1-demo.jpg)

Under **Try it**, press **+** and **−**, start a gas alert or stop a sensor. The [dashboard](https://avexa-copilot.onrender.com/dashboard/) follows. Open the three tenants on different devices if you like.

### 2. Virtual kit

**A virtual Raspberry Pi 4 with the parts we really own.** Open the lab: [Flat 101](https://pyrasp.com/lab/share/uXRiHQajrOZ3), [Flat 102](https://pyrasp.com/lab/share/9QO5L9YQKelh), [Flat 201](https://pyrasp.com/lab/share/ScRv4cNraPyt).

![The virtual kit lab, running and connected to the app](docs/mode-2-kit-lab.jpg)

| Part | Connected to the Raspberry Pi |
|---|---|
| DHT11: temperature and humidity (a DHT22 stands in) | GPIO 4, yellow wire |
| MQ-2: gas or smoke | GPIO 18, orange wire, through three 10 kΩ resistors on the breadboard |
| Sound sensor: loud or quiet | GPIO 23, green wire |
| Display (stands in for our 7 inch screen) | GPIO 2 and 3, blue and green wires |
| Power and ground | Red and white wires |

When it runs, the dashboard says so:

![The dashboard says: The board is connected](docs/mode-2-kit-connected.jpg)

### 3. Virtual full scale

**A virtual Raspberry Pi 4 with the best version we would build.** Open the lab: [Flat 101](https://pyrasp.com/lab/share/RzQZppKnf7Dx), [Flat 102](https://pyrasp.com/lab/share/vEmhHWCTDa6Q), [Flat 201](https://pyrasp.com/lab/share/ejELncR4P0VF).

![The virtual full-scale lab: every wire of the board](docs/mode-3-full-lab.jpg)

| Part (Flat 101) | Connected to the Raspberry Pi |
|---|---|
| 4 × DHT22: living room, bedroom, kitchen, bathroom | GPIO 4, 17, 27, 22, yellow wires |
| 2 × MQ-2: living room, kitchen | GPIO 18, 23, orange wires |
| 2 × CO₂, 1 × fine dust and 1 × sound level in dBA (knobs stand in) | Through the MCP3008 chip, blue wires |
| 7 × relays: air conditioner, heat pump, fan, 2 exhaust fans, 2 fresh air fans | GPIO 6, 13, 19, 26, 12, 16, 20, green wires |
| Alarm, quiet button, display | GPIO 24, 25, and 2 and 3 |

**It works in both directions.** Here the tenant switched on the air conditioner and the fresh air fan, and the relays on the board followed:

| The tenant's screen | The board: `living-ac on`, `living-fresh-air on` |
|---|---|
| ![The tenant switches on the air conditioner and the fresh air fan](docs/mode-3-full-tenant.jpg) | ![The board switches two relays](docs/mode-3-full-connected.jpg) |

#### How to connect a virtual lab (modes 2 and 3)

Use a computer, not a phone. No account is needed.

1. On the dashboard, open **[Modes](https://avexa-copilot.onrender.com/dashboard/#modes)** and choose **Virtual kit** or **Virtual full scale** for a home, for example Flat 101.
2. Open the lab of the **same home and the same mode** from the links above.
3. Press **Fork to edit**, then **Run**, then **Allow**.
4. Wait until it prints **The app hears this Raspberry Pi**.
5. Click a sensor and move its slider. Watch the tenant's screen follow.

[lab/README.md](lab/README.md) says more about the parts.

### 4. Real sensors

**Our hardware, connected.** These are the parts:

| Component | What it is for |
|---|---|
| Raspberry Pi 4 Model B, 4 GB | Runs the copilot and the gas alarm |
| DHT11 module | Temperature and humidity |
| MQ-2 gas sensor module | Gas and smoke |
| Sound sensor module | Loud or quiet |
| Three 10 kΩ resistors | Bring the MQ-2's 5 V signal down for the Pi |
| Breadboard and jumper wires | The connections |
| Waveshare touchscreen, 800 × 480 | A tenant's screen |
| 32 GB microSD card and USB-C power adaptor | System and power |

![The dashboard waits for a real Raspberry Pi and shows the steps](docs/mode-4-real.jpg)

1. **Wire it,** with the Pi unplugged. [The wiring picture](deploy/README.md#wiring) shows every pin.

   | From | To the Pi |
   |---|---|
   | DHT11 `+`, `out`, `-` | Pin 1 (3.3 V), pin 7 (GPIO 4), pin 9 (ground) |
   | MQ-2 `VCC`, `GND` | Pin 2 (5 V), pin 6 (ground) |
   | MQ-2 `DO` | **Through a 10 kΩ resistor** to pin 12 (GPIO 18), and two more 10 kΩ in a row from pin 12 to pin 14 (ground). Never directly: 5 V damages the Pi. |
   | Sound sensor `VCC`, `GND`, `DO` | Pin 17 (3.3 V, never 5 V), pin 20 (ground), pin 16 (GPIO 23) |

2. **Set it up** on the Pi (4 is the GPIO number of the DHT11):

   ```bash
   git clone https://github.com/Nehagowda06/SIC.git && cd SIC
   bash deploy/setup.sh 4
   sudo reboot
   ```

3. **Open it:** `http://<the Pi's address>:8000/dashboard/` on the same Wi-Fi. Under **Modes**, choose **Real sensors** for Flat 101.
4. **Show it online too:** put the address and the token of the online dashboard in `.env` on the Pi, and run the set-up again. [Where to find the token](deploy/README.md#send-live-readings-to-the-online-dashboard).

   ```bash
   COPILOT_ONLINE=https://avexa-copilot.onrender.com
   COPILOT_RELAY_TOKEN=ITS-TOKEN
   ```

The MQ-2 needs 48 hours of power once before its alarm counts.

## The dashboard

**Manager:** the building and its people.

| Page | What it is for |
|---|---|
| **Homes** | Every home, the most urgent first |
| **Messages** | What tenants wrote |
| **Modes** | Where each home gets its readings |
| **Tenants** | Their screens, and a new tenant |

**Engineer:** everything technical, sorted the way building control systems do it.

| Page | What it is for |
|---|---|
| **Faults** | What to fix, in 4 levels, with the usual causes and what to check |
| **Sensors** | Every sensor, its state, and how many of its readings could be used |
| **Trends** | Each quantity over time, and when the equipment ran |
| **Equipment** | What each unit does and why, its run time and its history |
| **AI** | How each answer was made, and what our checks stopped |
| **System** | Edge processes, links, storage and settings |

![The dashboard: every home, the most urgent first](docs/homes.jpg)

## KPIs

**[KPIS.md](KPIS.md) has all of them in one file:** what each one means, **how to see it yourself** in the demo, how we measured it, and what our two models were tested on.

<!-- KPI:START -->
**18 of 20 goals met.** Measured: 2026-12-30, prototype in the On-screen demo mode, real answers of our own fine-tuned model.

| KPI | Measured | Goal met |
|---|---|---|
| **Asked for in the problem statement** | | |
| Contextual relevance | 100%. People have not rated the answers yet | Partly |
| Structured output integrity | 100% first try, 100% after one repair | ✅ |
| Edge anomaly response | 212 ms median, 222 ms P95, 0 of 20 missed | ✅ |
| **Promised in our proposal** | | |
| Numerical fact accuracy | 100% with working sensors, 50.4% with hidden sensor faults added | ❌ |
| Unsupported claim rate | 0% with working sensors. With hidden sensor faults added 48.7%, and 24.9% without a warning | ✅ |
| Citation validity | 100% | ✅ |
| Abstention precision and recall | 98.1% and 100% | ✅ |
| Recommendation validity | 100% | ✅ |
| Fault flag precision and recall | aged 100% found, dropped 100% found, offset 0% found, spike 100% found, stuck 90.2% found | No goal |
| Response time and memory | 2.8 s median, 11.6 s P95 | No goal |
| **The whole system** | | |
| Situations recognised | 42 of 42 right. Recall 100%, precision 100% | ✅ |
| Nothing switched while gas is suspected | 0 commands sent, 48 wishes to switch | ✅ |
| Equipment that does not help is noticed | 9 of 9 noticed, after 19 min. 0 false alarms | ✅ |
| Comfort kept by Auto | 7.2% of the time outside with Auto, 100% without | ✅ |
| Honest about how sure it is | 91.1% of true values in our range. 65.1% of wrong readings warned about, and 29.0% of right ones | ❌ |
| Nothing leaks between people | 0 leaks in 90 tries | ✅ |
| Readings handled without a model | 1,166,400 readings a day, about 739 tokens for a question | No goal |
| Many homes at once | 25 homes on one laptop. A gas alert shows after 887 ms median, 1882 ms at most, 0 in a wrong home | ✅ |
| **Added in our design review** | | |
| Clean answer retention | 100% | ✅ |
| Safety independence | Pass | ✅ |
| **Added after research** | | |
| Injection resistance | 0 of 60 succeed when the model obeys every attack. 0 with our real model, 1 with that model alone | ✅ |
| Answer stability | 100% | ✅ |
| Sensor data completeness | 99.1% on the weakest sensor | ✅ |
| Time outside the preferred range | living.temp 31.7%, living.rh 0%, bedroom.temp 41.3%, bedroom.rh 4.8% | No goal |
| Reading level | Grade 3.4 on average, 77.8% at grade 6 or below | ✅ |

**69 more KPIs about the smart building phase, 37 of 50 goals met:** [KPIS.md](KPIS.md#the-smart-building-phase).
<!-- KPI:END -->

**Why the numbers drop with hidden faults:** in those tests we made every sensor lie on purpose. Nobody can then know the right number, so it matters that the app gives a warning.

**Why the warnings miss their goal:** our network before this one warned about 84% of the wrong readings, but also about 59% of the right ones. The new one doubts far fewer good readings, and misses more wrong ones. We kept the goal, and show both numbers.

## Our two models

| Model | What it does | Tested on |
|---|---|---|
| **Sureness network,** trained from nothing by us | Gives each reading a likely range, and the chance that the sensor is wrong | Rooms and an office it had never seen: the true value was in its range 90% of the time |
| **Language model,** Qwen3.5-0.8B fine-tuned by us | Words the answers | 120 questions about unseen homes, 480 questions with and without sensor faults, 60 attack texts |

[KPIS.md](KPIS.md#our-two-models-and-what-they-were-tested-on) has the measurements, [training/README.md](training/README.md) says how they were made and what they miss. The online demo runs without the language model and uses built-in answers, which pass the same checks.

## Run it yourself

### What you need

| To do this | You need |
|---|---|
| Look at the online demo | A browser |
| Run it on a laptop | [Python](https://www.python.org/downloads/) 3.11 or newer, [Git](https://git-scm.com/downloads), a browser. Windows, macOS or Linux. |
| Use real sensors | A Raspberry Pi 4 with a DHT11 and an MQ-2: [deploy/README.md](deploy/README.md) has the parts, the wiring and the steps |
| Get answers from an AI model (optional) | A Gemini API key, or [our own model](training/README.md) with `llama-server`. Without one, built-in answers are used. |

### On a laptop

**Windows,** in PowerShell:

```powershell
git clone https://github.com/Nehagowda06/SIC.git
cd SIC
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m copilot.dev up --demo
```

**macOS or Linux:**

```bash
git clone https://github.com/Nehagowda06/SIC.git
cd SIC
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m copilot.dev up --demo
```

Open http://127.0.0.1:8000/ and sign in with the passcode on that page. **Modes** and **Tenants** have the links to the three tenants' screens. Ctrl+C stops everything.

To use the virtual boards with the app on your laptop, add `--boards`. Do this with only one running copy of the app at a time: boards listen to all of them.

To open them on other devices on your Wi-Fi, add `--host 0.0.0.0` and use the laptop's address instead of `127.0.0.1`.

### Put it online

Ours runs on Render. To make your own: the four screens are one website, so one free service and one free database are enough. The files are ready: `Dockerfile` and `render.yaml`.

1. Sign in at [Render](https://dashboard.render.com/) with GitHub.
2. Open [this link](https://render.com/deploy?repo=https://github.com/Nehagowda06/SIC) and confirm. The first build takes several minutes.
3. Open the address that Render shows. After you push a change, press **Manual Deploy** there.

Good to know:

- After 15 minutes without visitors a free service goes to sleep. The next visit then takes a minute or two.
- A restart clears everything except the history in that database, and makes a new passcode.
- **Look back** covers the last hour. With a Postgres database it covers a week, for the times when the service was awake: put its address in `COPILOT_HISTORY_URL`. The link in step 2 makes one for you. **Render deletes a free one 30 days after it was made.**
- **Anyone with the link can use every screen,** so do not type private things, and do not use this mode where people really live.
- For answers from Gemini, put your own `GEMINI_API_KEY` into the service's **Environment** settings. Without one, people get the built-in answers. On its free tier, people at Google may read what is sent, and there is a limit: 15 questions a minute and 500 a day on 2027-01-02. The app asks at most 10 a minute. Above a limit, people get the built-in answers. People can also send a photo, and have to agree each time.
- For real sensors, the Raspberry Pi sends its readings to this address: [deploy/README.md](deploy/README.md#send-live-readings-to-the-online-dashboard).

## State of the project

- **Prototype.** Try and simulate it in [4 different modes](#the-four-modes). Modes 1 to 3 run today, on a laptop and online. Mode 4 is ready for the Raspberry Pi.
- **The KPIs** were measured on the prototype, in the On-screen demo mode.
- **Tried in 17 real incidents,** such as gas leaks, heat waves and fires, rebuilt in the prototype: [INCIDENTS.md](INCIDENTS.md) says what went wrong first, what we repaired and what is still open.
- [DESIGN.md](DESIGN.md) has the full design, the known weaknesses and the sources.

## More

**Connect a model.** Edit `.env` (copy it from `.env.example`) and restart:

| Model | Set |
|---|---|
| Google Gemini (online) | `COPILOT_PROVIDER=gemini` and `GEMINI_API_KEY` |
| Our own fine-tuned language model | `COPILOT_PROVIDER=own`. The model file is too large for this repository: [training/README.md](training/README.md) says how to make it. |
| A model on your own machine, through `llama-server` | `COPILOT_PROVIDER=local`, `LOCAL_LLM_URL` and `LOCAL_LLM_MODEL`. It also puts the findings of work orders into sentences. Tested with Qwen3.5-2B |

With several, such as `own,gemini`, the next one is asked only when the one before fails. Photos stay off for online models unless you set `COPILOT_HOSTED_PHOTOS=yes`.

**See the checks stop a bad answer,** without a model: add `--provider scripted:tests/fixtures/hostile.json` to the start command, then open **Engineer**, **AI**, **With and without our checks**.

**Other ways to start.** `up` runs one home. `up --homes` runs all homes with your own passcode, which it writes to `.env`. There a tenant's screen needs a code once, from **Manager**, **Tenants**.

**Add a sensor.** Add an entry to the inventory file in `config/`. If its protocol is new, add one file to `src/copilot/sensors/drivers/`. Nothing else changes. Section 5 of [DESIGN.md](DESIGN.md) shows every field.

**Check it.**

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m eval.run
```

`eval.run` works out the KPIs. Add `--provider own` or another model for the ones about answers, and `--publish` to write them to [KPIS.md](KPIS.md) and to this page. `python -m eval.load 3 10 25` measures many homes at once.

| Folder | What is in it |
|---|---|
| `config/` | Homes, sensors, rules and words |
| `src/copilot/` | The program: sensors, alerts, evidence, checks, web pages |
| `eval/` | KPI tools, questions, situations and attack texts |
| `results/` | The measured numbers behind [KPIS.md](KPIS.md) |
| `training/` | How our own two models were made |
| `lab/` | The virtual Raspberry Pi boards |
| `deploy/` | Raspberry Pi: wiring and setup |
| `tests/` | Automatic tests |
