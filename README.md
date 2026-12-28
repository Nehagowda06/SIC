# Indoor Climate and Safety Copilot

Team AVEXA, Samsung SIC hackathon.

A Raspberry Pi watches the rooms of a home, and one dashboard looks after several homes. People ask questions in plain words, or the system speaks up by itself when a room gets uncomfortable. Every statement on the screen is checked against sensor readings first. When something cannot be known, it says so. **Every temperature and humidity also comes with how sure we are,** worked out by a small neural network of our own.

> **Online demo: https://avexa-copilot.onrender.com**
>
> It sleeps when nobody uses it, so the first visit can take a minute or two.

| A tenant's screen | The manager's dashboard |
|---|---|
| ![A home in 3D, with demo controls](docs/tenant.jpg) | ![Every home, the most urgent first](docs/homes.jpg) |

This is a prototype to support decisions. **It is not a certified gas alarm.**

## The four screens

| Screen | Address | For |
|---|---|---|
| Dashboard | [`/dashboard/`](https://avexa-copilot.onrender.com/dashboard/) | The manager (**Manager**) and whoever looks after the sensors (**Engineer**). The sign-in page of the demo shows the passcode. |
| Flat 101 | [`/tenant/flat-101/`](https://avexa-copilot.onrender.com/tenant/flat-101/) | A tenant |
| Flat 102 | [`/tenant/flat-102/`](https://avexa-copilot.onrender.com/tenant/flat-102/) | A tenant |
| Flat 201 | [`/tenant/flat-201/`](https://avexa-copilot.onrender.com/tenant/flat-201/) | A tenant |

Open them on different devices, near or far. They are connected: what a tenant changes or writes shows on the dashboard within a few seconds, and the other way round.

**Where readings come from.** On the dashboard, the manager chooses one of four sources for each home, or for all of them:

![Where the readings of each home come from](docs/where-readings-come-from.jpg)

| Source | What it is |
|---|---|
| **On-screen demo** | Simulated sensors. The tenant's screen has controls for the temperature, the humidity, a gas alert and a failing sensor. |
| **Virtual kit** | A simulated Raspberry Pi 4 with only the parts we own |
| **Virtual full scale** | A simulated Raspberry Pi 4 with the best set of parts we would build |
| **Real sensors** | A real Raspberry Pi. If its gas sensor reacts, that home switches to it by itself. |

A home whose sensors do not answer says so, and never shows a simulated value in their place.

## Virtual Raspberry Pi boards

Use a computer, not a phone. No account is needed.

1. On the dashboard, choose **Virtual kit** or **Virtual full scale** for the home.
2. Open its board below and press **Fork to edit**. The link itself is read-only, so this makes your own copy.
3. Press **Run**, then **Allow**, so the board may reach the app. The first run downloads about 14 MB.
4. Click a sensor and move its slider. The tenant's screen follows, and the app switches the relays on the board.

| Home | Kit | Full scale |
|---|---|---|
| Flat 101 | [Open](https://pyrasp.com/lab/share/WB6chlrcWnSa) | [Open](https://pyrasp.com/lab/share/hb4ShjxfYkWe) |
| Flat 102 | [Open](https://pyrasp.com/lab/share/QZIxumgyjIlI) | [Open](https://pyrasp.com/lab/share/Xf3AIKXi8efY) |
| Flat 201 | [Open](https://pyrasp.com/lab/share/0E72Agk5loWQ) | [Open](https://pyrasp.com/lab/share/Pu7d9iaHuqGQ) |

[lab/README.md](lab/README.md) says what is on them and what stands in for what. The same boards are files in `lab/`, in case the site changes.

## What you need

| To do this | You need |
|---|---|
| Look at the online demo | A browser |
| Run it on a laptop | [Python](https://www.python.org/downloads/) 3.11 or newer, [Git](https://git-scm.com/downloads), a browser. Windows, macOS or Linux. |
| Use real sensors | A Raspberry Pi 4 with a DHT11 and an MQ-2: [deploy/README.md](deploy/README.md) has the parts, the wiring and the steps |
| Get answers from an AI model (optional) | A Gemini API key, or [our own model](training/README.md) with `llama-server`. Without one, built-in answers are used. |

## Run it on a laptop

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

Open http://127.0.0.1:8000/ and sign in with the passcode on that page. **Where readings come from** has the links to the three tenants' screens. Ctrl+C stops everything.

To use the virtual boards with the app on your laptop, add `--boards`. Do this with only one running copy of the app at a time: boards listen to all of them.

To open them on other devices on your Wi-Fi, add `--host 0.0.0.0` and use the laptop's address instead of `127.0.0.1`.

## Try this

1. Open a tenant's screen, then **Ask**: *What is the CO₂ level?* There is no such sensor, so it says that it cannot know.
2. On a tenant's screen, raise the temperature under **Try it**. Watch the dashboard, and see **Look back** change colour.
3. Press **Start a gas alert**. That tenant's screen turns red, with fixed safety steps that no AI writes. The dashboard says what is happening, and in which home.
4. Raise the temperature, then ask *What should I do?* The answer ends with an offer to set the temperature. Nothing changes until you say yes. Every reading says how sure we are.
5. Open **Menu**, then **Ask me, or Auto**, and choose **Auto**. Now the home stays in your range without asking, and each room page says what was switched and why.
6. Run a virtual board and move one of its sliders.
7. On a tenant's screen, open **Menu** and tell the manager about a problem. It appears under **Messages**.
8. On the dashboard, choose **Engineer**, then **Answers**, to see how an answer was made and checked.

## Put it online

Ours runs on Render. To make your own: the four screens are one website, so one free service and one free database are enough. The files are ready: `Dockerfile` and `render.yaml`.

1. Sign in at [Render](https://dashboard.render.com/) with GitHub.
2. Open [this link](https://render.com/deploy?repo=https://github.com/Nehagowda06/SIC) and confirm. The first build takes several minutes.
3. Open the address that Render shows. After you push a change, press **Manual Deploy** there.

Good to know:

- After 15 minutes without visitors a free service goes to sleep. The next visit then takes a minute or two.
- A restart clears everything except the room history, and makes a new passcode.
- The room history of the last week (**Look back**) is in a Postgres database. **Render deletes a free one 30 days after it was made.** Any other Postgres works too: put its address in `COPILOT_HISTORY_URL`.
- **Anyone with the link can use every screen,** so do not type private things, and do not use this mode where people really live.
- For answers from Gemini, add `GEMINI_API_KEY` and set `COPILOT_PROVIDER` to `gemini` in the service's **Environment** settings. On its free tier, people at Google may read what is sent. We have not tried this with a real key.
- For real sensors, the Raspberry Pi sends its readings to this address: [deploy/README.md](deploy/README.md#send-live-readings-to-the-online-dashboard).

## Our own models

| Model | What it does | Runs |
|---|---|---|
| **Sureness network,** trained from nothing by us | Gives each reading a likely range, and the chance that the sensor is wrong | Always, inside the app |
| **Language model,** Qwen3.5-0.8B fine-tuned by us | Words the answers | Only when you connect it (see below) |

The network never writes text, and the language model never decides how sure we are. Without a language model, built-in answers are used. [training/README.md](training/README.md) says how both were made, how they were checked, and what they miss.

## State of the project

- **Works:** everything above, on a laptop and in a container with the limits of Render's free plan.
- **Not tried yet:** a real Raspberry Pi with real sensors. We tested sending live readings with a stand-in program, not with a Pi.
- **No measured results yet.** Our tools for the KPIs work, but they have only run on simulated sessions.
- [DESIGN.md](DESIGN.md) has the full design, the known weaknesses and the sources.

## More

**Connect a model.** Edit `.env` (copy it from `.env.example`) and restart:

| Model | Set |
|---|---|
| Google Gemini (online) | `COPILOT_PROVIDER=gemini` and `GEMINI_API_KEY` |
| Our own fine-tuned language model | `COPILOT_PROVIDER=own`. The model file is too large for this repository: [training/README.md](training/README.md) says how to make it. |
| A model on your own machine, through `llama-server` | `COPILOT_PROVIDER=local`, `LOCAL_LLM_URL` and `LOCAL_LLM_MODEL` |

With several, such as `own,gemini`, the next one is asked only when the one before fails. Photos stay off for online models unless you set `COPILOT_HOSTED_PHOTOS=yes`.

**See the checks stop a bad answer,** without a model: add `--provider scripted:tests/fixtures/hostile.json` to the start command, then open **Engineer**, **Compare**.

**Other ways to start.** `up` runs one home. `up --homes` runs all homes with your own passcode, which it writes to `.env`. There a tenant's screen needs a code once, from **Manager**, **Screens**.

**Add a sensor.** Add an entry to the inventory file in `config/`. If its protocol is new, add one file to `src/copilot/sensors/drivers/`. Nothing else changes. Section 5 of [DESIGN.md](DESIGN.md) shows every field.

**Check it.**

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m eval.run
```

`eval.run` works out the KPIs. With simulated sensors or no model it is only a check of the tools, and says so.

| Folder | What is in it |
|---|---|
| `config/` | Homes, sensors, rules and words |
| `src/copilot/` | The program: sensors, alerts, evidence, checks, web pages |
| `eval/` | KPI tools, questions and attack texts |
| `training/` | How our own two models were made |
| `lab/` | The virtual Raspberry Pi boards |
| `deploy/` | Raspberry Pi: wiring and setup |
| `tests/` | Automatic tests |
