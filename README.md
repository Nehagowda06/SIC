# Indoor Climate and Safety Copilot

Team AVEXA, Samsung SIC hackathon.

A Raspberry Pi watches the rooms of a home. One dashboard looks after several homes. People ask questions in plain words, or the system speaks up by itself when a room gets uncomfortable. Every statement on the screen is checked against real sensor readings first. When something cannot be known, it says so.

- **Home monitor**, for the people who live there: a 3D view of the home, set the temperature, ask a question, tell the manager. When nobody uses it, it turns to a black screen that needs little power. No sign-in.
- **Dashboard**, for the building manager and engineers: every home at once, tenants' messages, notices, screens and sensors. It has a **Manager** mode and an **Engineer** mode behind a passcode.

This is a prototype to support decisions. It is not a certified gas alarm.

**State of the project:** the software works on a laptop with simulated sensors. It has not run on our Raspberry Pi yet. [DESIGN.md](DESIGN.md) is the full design and the source of truth.

## Start it on a laptop

You need Python 3.11 or newer. In PowerShell, from this folder:

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m copilot.dev up
```

- Home monitor: http://127.0.0.1:8000/
- Dashboard: http://127.0.0.1:8000/dashboard/

The first start writes a random dashboard passcode to `.env`, as `COPILOT_PASSCODE`. Change it there if you like (at least 6 characters). Never commit `.env`.

**Several homes:** `python -m copilot.dev up --homes` starts the three simulated homes in `config/homes.yaml`. Each screen is then connected once, with a code from **Dashboard, Manager, Screens**.

## See it react

On the dashboard, choose **Engineer**, then **Signals**, and press a button under **Try a fault**. Or, from a second terminal:

```powershell
.venv\Scripts\python -m copilot.dev inject heat_and_humidity
.venv\Scripts\python -m copilot.dev inject gas_rise
```

`inject` also works while the web server is stopped. That is how to show that gas alerts do not depend on it.

## Connect a language model

Without a model, built-in answers are used. To connect one, edit `.env` and restart:

| Model | Set |
|---|---|
| Google Gemini (online) | `COPILOT_PROVIDER=gemini` and `GEMINI_API_KEY` |
| Our own fine-tuned model ([training/README.md](training/README.md)) | `COPILOT_PROVIDER=own` |
| A model on your own machine, through `llama-server` | `COPILOT_PROVIDER=local`, `LOCAL_LLM_URL` and `LOCAL_LLM_MODEL` |

List several to have a fallback: with `COPILOT_PROVIDER=own,gemini`, Gemini is asked only when our own model fails.

On Gemini's free tier, people at Google may read what is sent. Photos stay off for online models unless you set `COPILOT_HOSTED_PHOTOS=yes`.

To see the checks at work without a model, use prepared hostile replies, then open **Engineer**, **Compare**:

```powershell
.venv\Scripts\python -m copilot.dev up --provider scripted:tests/fixtures/hostile.json
```

## Add a sensor

1. Add an entry to the inventory file in `config/`. The example in section 5 of [DESIGN.md](DESIGN.md) shows every field.
2. If its protocol is new, add one file to `src/copilot/sensors/drivers/`.

Nothing else changes: the sensor appears on both screens. If the entry has a mistake, the program stops and says which entry is wrong and why.

## On the Raspberry Pi

[deploy/README.md](deploy/README.md) sets up our kit: the Pi with its DHT11 and touchscreen, a laptop as the dashboard, and two phones as tenants. The sensors and the web pages run as separate services, so one can fail without the other.

## Check it

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m eval.run
```

`eval.run` works out the KPIs and saves them in `data/eval/`. The dashboard shows them under **Engineer**, **KPIs**. With simulated sensors or no model it is only a check of the tools, and says so. For real results, export recorded sessions and pass them in:

```powershell
.venv\Scripts\python -m copilot.dev export SESSION_ID data/session1.csv
.venv\Scripts\python -m eval.run data/session1.csv --provider gemini
```
