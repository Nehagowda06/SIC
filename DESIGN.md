# Design: Evidence-Grounded Indoor Climate & Safety Copilot

Team AVEXA, Samsung SIC hackathon. This file is the source of truth for the project.

- **Precedence:** this file, then the code, then the accepted proposal PDF. Where this file and the proposal differ, section 12 says why.
- **If code and this file disagree, stop.** Work out which is right and fix the other in the same change.
- **Update section 1 at the end of every working session.**

## 1. Current state

| Item | Status (2026-12-24) |
|---|---|
| Code | **M0 is done on a laptop with simulated sensors:** both processes, home monitor, dashboard, gate, evaluation tools. The test suite passes. |
| Hardware kit | Component list not received. No sensor, board or Pi model is confirmed. Only one real driver exists (`gpio_digital`), tested with mock pins, never on a Pi. |
| LLM | **No real model has been tried.** The Gemini and local clients are tested against a stand-in server only. Defaults are in section 7. |
| Results | None. `eval/` runs, but only on simulated sessions with no model. It labels such a run "a check of the tools, not a result". Every number in section 10 is a target. |

Known weaknesses, found by our own tests:

- **A slow offset in a sensor goes unnoticed** unless the channel has a `drift` block, and we have not measured how well that works. The built-in answers then state the wrong value with no warning.
- **Two of our 36 attack texts still get past the gate** if a model obeys them completely. Both are hedged possible causes ("may be ... because the window is open"), which the screen labels as not verified. That number flatters us, because we fixed the rules against these texts. On its first try, our last new batch got 3 of 6 through.
- No human has rated or audited any answer yet.

Open questions, in the order they block work:

1. What is in the kit? (Blocks M1. Use the checklist in section 11.)
2. Is there an ADC in the kit, and a camera or microphone?
3. What are the submission date and demo format?
4. Do the rules allow a hosted model during judging, and will the venue have internet?

## 2. What we are building

A Raspberry Pi watches a room with whatever sensors the kit provides. When conditions deteriorate, or when someone asks, a multimodal GenAI model explains what is happening and recommends actions. Every factual statement shown to the user must trace to sensor evidence. When the evidence is missing or bad, the system says what it cannot establish and why.

**Our contribution** is the claim-to-evidence contract and the measured effect of enforcing it. It is not a new model, agent or control algorithm.

**How the brief maps to the build**

| The problem statement asks for | Where it lives |
|---|---|
| Multi-sensor telemetry on a Pi | `sensors/`, `edge/`, `store/` |
| Captures ambient room conditions; multimodal | Photo from Pi camera **or phone upload**, optional sound level (section 7) |
| Triggered on deterioration or on request | `events` table (automatic) and `POST /api/ask` (on request) |
| Natural-language explanation | `evidence/` → `llm/` → `gate/` |
| Personalized AC/HVAC/ventilation recommendations | Occupant profile + `rules.yaml` + `actions.yaml` |
| Instant emergency hazard summary | Fixed template from `edge/`, with no LLM in the path |
| Building management and copilot UI | Two screens, below |
| KPIs: relevance, structured output, edge response, bonus | Section 10 |

**Two screens, for two kinds of people**

| Screen | For | Access | Shows |
|---|---|---|---|
| **Home monitor**, `/` | People in the rooms | No sign-in | The home in 3D, each room in plain words, how it feels, questions, photo, preferences, gas alert. Nothing technical. |
| **Dashboard**, `/dashboard/`, **Manager** mode | Building manager | Passcode | What needs attention, rooms against preferences, sensor health in plain words, alerts, questions |
| **Dashboard**, **Engineer** mode | Whoever looks after the sensors | Same passcode | Live signals, raw rows and flags, wiring, calibration, how each answer was made, Compare, KPIs, simulated faults |

- The server checks access on every request (`api/access.py`). Hiding a button is never the only protection.
- **Residents' questions stay private.** The dashboard counts them but never gets their text. The monitor cannot read dashboard questions.
- Residents and staff each confirm an alert for themselves. One never clears it for the other.

**Not in scope for v1:** physical HVAC control, forecasting, fine-tuning, vector databases, user accounts (one shared passcode opens the dashboard), several buildings or several Pis, cloud storage.

## 3. Rules that are never broken

1. **Residents and the Manager mode only see text that passed the gate.** The LLM has no free-text field that reaches the screen. Two Engineer pages show unchecked model text on purpose, clearly marked: blocked statements under Answers, and the left side of Compare.
2. **The safety path never depends on the LLM, the network, the API process or the UI.** Kill all four and alerts still fire.
3. **Quality flags never silence a hazard alert.** A real gas leak looks like a spike. On hazard channels, `SPIKE`, `DRIFT_CANDIDATE` and high `OUT_OF_RANGE` readings still count.
4. **No alert does not mean safe.** Never output "safe", "all clear" or "no gas". If a hazard sensor is warming up, stale or missing, say that gas monitoring is unavailable.
5. **Never name a gas** unless the channel is `selective: true` and calibrated. No MQ-series sensor qualifies. The alert is "gas or smoke sensor response is elevated, type unknown".
6. **Never infer a quantity from an unrelated sensor.** No CO₂ from MQ sensors. "eCO2" from SGP30 or CCS811 chips is an estimate computed from VOC/H₂ response, so it is never shown as CO₂.
7. **Raw observations are append-only.** Never edit, delete, interpolate or smooth them. Flags and derived values live in separate tables.
8. **Simulated and replayed data is labelled everywhere,** from the database row to the UI banner. Never present it as live.
9. **During an active gas alert, never recommend switching anything on or off,** including AC and exhaust fans, because a switch can spark. Hazard text is fixed, not generated.
10. **The LLM cannot raise, clear, downgrade or reword an alert.**
11. **Never report a KPI that was not produced by `eval/`** from a saved run. Live figures on the Manager page (for example, usable readings today) are not KPIs. A run on simulated sessions or without a model is never called a result.

## 4. Architecture

```
 Pi sensors ─┐
 simulator  ─┼─► collector ─► observations ─► quality flags ─► events ──┐
 replay     ─┘       │         (SQLite, append-only)                    │
                     └─► safety rules ─► alert (buzzer/LED/screen)      │
 ═══════════════ process: edge ═══════════════════════════════════════  │
 ═══════════════ process: api ════════════════════════════════════════  ▼
 question / photo / event ─► router ─► evidence pack ─► LLM ─► gate ─► render ─► UI
                                            └──────── template ───────────┘
```

**Two processes, one SQLite file.**

- `edge` collects, flags, runs safety rules and drives local alerts. It starts first and restarts on its own (systemd). It must never import `llm`, `gate`, `api` or anything that calls the internet.
- `api` serves the UI, builds evidence, calls the LLM and runs the gate. It can crash without affecting `edge`.
- An optional third process, `llama-server`, runs a local model.

SQLite in WAL mode is the only link between them, with `busy_timeout` set. Each table has exactly one writing process. (`dev_injections`, for simulated faults only, is written by `api` or the `copilot.dev` tool.) There is no message broker. If the kit includes an ESP32 or Arduino, it is just another sensor driver (serial or MQTT) behind the same interface. Wire hazard sensors to the Pi directly, so an alert never depends on Wi-Fi.

**Settled choices**

| Area | Choice | Reason |
|---|---|---|
| Language | Python, written for 3.11 | Runs on the Pi OS releases we may be given and on a newer laptop Python |
| Contracts | Pydantic v2 | One definition for validation and the LLM's JSON Schema |
| Config files | PyYAML | Hand-edited files need comments, which JSON has not |
| Web | FastAPI on uvicorn + static HTML/JS, no build step | Fewer moving parts on a Pi |
| Photos | Pillow | Checks the type, shrinks the photo and drops its EXIF data |
| 3D view | three.js 0.188.0, bundled once into `web/vendor/three.js` | Real 3D that loads offline. `web/vendor/README.md` says how to rebuild it. Without WebGL the monitor falls back to text. |
| Font | Atkinson Hyperlegible Next, in the repo | Made for people with low vision |
| Model calls | Python's own `urllib` | No client library to keep up to date |
| Tests only | pytest, httpx, gpiozero (mock pins) | Not needed on the Pi |
| Front-end assets | Vendored in the repo, no CDN | The UI must load offline |
| Live updates | Server-sent events | One-way is enough |
| GPIO | `gpiozero` | `RPi.GPIO` does not work on a Pi 5. Do not hard-code a gpiochip number. |
| Retrieval | SQL by channel and time window | Telemetry is structured, so embeddings add error and no value |

### Repository layout

```
config/     inventory.sim.yaml  (inventory.yaml comes with the kit)
            lexicon.yaml   every quantity we can name, its words and limits
            words.yaml     the only ordinary words a model may use
            rules.yaml  actions.yaml  profile.default.yaml  scenarios.yaml  kpis.yaml
src/copilot/
  contracts/   Pydantic models. Imports nothing else from this package.
  policy/      Loads and checks config/. Text rules, conditions, fixed hazard text.
  sensors/     base.py  registry.py  sim.py  replay.py  drivers/
  quality/     flag functions (pure)
  store/       schema.sql  repository.py  clock.py
  edge/        collector.py  safety.py  events.py  outputs.py  notice.py  lock.py  __main__.py
  evidence/    router.py  derive.py  pack.py  telemetry.py (raw input for systems A and B)
  llm/         base.py  pipeline.py  prompt.py  template.py  openai_compat.py  gemini.py
               scripted.py  baseline.py (requests for systems A and B)  prompts/
  gate/        gate.py  render.py     Pure functions, no I/O.
  api/         app.py  service.py  access.py  home.py  photos.py
    web/       index.html  monitor.js  home3d.js   the home monitor
      dashboard/  shared/  vendor/
  dev.py       laptop helper: up, inject, export
eval/       run.py  traces.py  world.py  systems.py  said.py  scorer.py  standalone.py
            questions.yaml  rubric.yaml  attacks.yaml
tests/      data/ (gitignored)      deploy/ (systemd units, not written yet: M5)
```

Import rules, enforced by a test: `contracts` imports nothing internal, `edge` never imports `llm`/`gate`/`api`, `eval/scorer.py` never loads `gate`, not even indirectly, and the product never imports `eval`.

## 5. Connecting sensors

**Adding a sensor is one YAML entry, plus one driver file if the protocol is new. Nothing else changes.** If adding a sensor needs an edit outside `config/` and `sensors/drivers/`, the design has been broken, so fix that first.

```python
class RawReading(BaseModel):
    channel_id: str
    value: float | None        # None means the read failed
    raw: float | int | None    # e.g. ADC counts, kept for audit
    error: str | None = None   # required when value is None

class SensorDriver(Protocol):          # constructed with its DeviceConfig
    def open(self) -> None: ...
    def read(self) -> list[RawReading]: ...
    def close(self) -> None: ...
```

- Drivers only read and decode. The collector owns timing, timestamps, timeouts, flags and storage.
- A failed read is returned with `value=None` and is stored. The gap is evidence, and abstentions cite it.
- Split decoding from I/O (`decode(bytes) -> value`) so it can be tested on a laptop.
- Import hardware libraries inside `open()`, never at module level. They belong to the optional `[pi]` dependency group.
- Each device runs in its own thread with a deadline, so one hung bus cannot stall the hazard channel.
- `sim` and `replay` are ordinary drivers. Everything downstream is identical for real and simulated data.

```yaml
# config/inventory.yaml. Example only, until the kit is confirmed.
site_id: demo
emergency_number: "ask the venue"      # required, no default
outputs:
  - {kind: gpio_buzzer, pin: 17}       # also: console, beep, screen
zones:
  room-1:
    label: Demo room
    plan: {x: 0, y: 0, width: 4, depth: 3, kind: office, openings: [{kind: window, wall: north}]}   # for the 3D view
devices:
  - device_id: climate-1
    model: DHT11                 # exact marking on the part
    driver: dht                  # sensors/drivers/dht.py, not written yet
    zone_id: room-1
    bus: {type: gpio, pin: 4}
    interval_s: 2
    channels:
      - channel_id: room1.temp
        measurand: air_temperature   # a name from lexicon.yaml
        unit: degC
        range: [0, 50]           # from the datasheet
        accuracy: 2.0
        resolution: 1.0
        stuck_after_s: null      # coarse sensors repeat values normally
        calibration: factory
        may_claim: [air_temperature]
  - device_id: gas-1
    model: MQ-2
    driver: ads1115_mq           # not written yet
    zone_id: room-1
    bus: {type: i2c, address: 0x48, adc_channel: 0}
    interval_s: 1
    channels:
      - channel_id: room1.gas
        measurand: gas_response_ratio   # Rs/R0, not ppm
        unit: ratio
        range: [0, 10]
        resolution: 0.01
        hazard: true
        selective: false
        alarm: {direction: below, trigger: 0.6, clear: 0.8}   # placeholders, set from our own clean-air baseline
        burn_in_s: 172800               # 48 h once, on first use, per datasheet
        warmup_s: 300                   # after every power-up; placeholder, measure on our part
        calibration: none
        may_claim: [gas_response_ratio]
```

- A mistake in the file stops the edge process at once, with a message that names the channel. It never runs on a half-understood inventory.
- A channel that names a gas, CO₂ included, needs `selective: true` and a calibration. A true CO₂ sensor has both. No MQ sensor may be marked selective.
- After a burn-in or calibration, record it: `python -m copilot.edge burn-in-done …` or `calibrate …`.
- An optional `drift: {baseline_s, recent_s, threshold}` block turns on the drift check for a channel.

### Likely kit parts

| Part | We may say | We may not say |
|---|---|---|
| DHT11 / DHT22 / BME280 | Temperature, humidity (pressure on BME280), derived dew point and heat index | PMV/PPD, "comfortable by standard", ventilation quality |
| MQ-x + ADC | Response relative to its clean-air baseline | ppm, a gas name, CO₂, air quality index |
| MQ-x, digital pin only | Above or below a hand-set threshold | Any magnitude or trend |
| BME680 / SGP30 / CCS811 | VOC-related index as documented by the vendor | CO₂ |
| NDIR or photoacoustic CO₂ (MH-Z19, SCD4x) | CO₂ in ppm | Overall air quality from CO₂ alone |
| PMS5003 / SDS011 | PM₂.₅ with its averaging window | Comparing one instant reading with a 24 h or annual guideline |
| Sound module (KY-038 type) | Relative loudness | dB SPL |
| PIR | Motion detected | Occupancy count, or "nobody is here" |

### Wiring facts to check before powering anything

- **The Pi has no analog input.** An analog MQ or sound sensor needs an ADC (MCP3008 or ADS1115). Without one, only the module's digital threshold pin is usable.
- **Pi GPIO is 3.3 V and not 5 V tolerant.** MQ modules run at 5 V and can output close to 5 V. Use a voltage divider before the ADC or GPIO, and run the ADC at 3.3 V.
- **MQ sensors need long preheating:** at least 48 h in most MQ-2 datasheets, 24 h in some. **Power them the day the kit arrives.**
- **Only the Pi 5 has a real-time clock, and it needs a battery.** Any other Pi has the wrong time after an offline boot.
- DHT sensors are timing-sensitive. Prefer the kernel `dht11` overlay over bit-banging from Python, and confirm it on the real board.

## 6. Data, quality and evidence

### Tables

| Table | Writer | Holds |
|---|---|---|
| `observations` | edge | channel, zone, value, raw, unit, error, `ts_utc`, `mono_ns`, `boot_id`, `clock_synced`, `origin` (live/sim/replay), `session_id`, `inventory_hash` |
| `quality_flags` | edge | observation, flag, detail, validator version |
| `alerts`, `events` | edge | kind, state changes, triggering observation IDs, timings; rooms leaving the preferred range |
| `edge_status`, `inventory_versions` | edge | heartbeat, and every inventory ever used |
| `calibrations` | edge | channel, R0 or offset, method, when, burn-in completed |
| `derived` | api | metric, function version, window, `n_used`, `n_excluded`, value |
| `snapshots` | api | photo path, source, hash, time |
| `asks`, `responses` | api | question or event, where it was asked, evidence pack, raw LLM output, tries, first-pass result, gate result, model, latency |
| `profile`, `alert_acks` | api | occupant preferences; who has seen an alert (resident, staff) |

Order and measure intervals with `mono_ns` inside one `boot_id`. Use `ts_utc` for display only when `clock_synced` is true.

### Quality flags

| Flag | Meaning | Effect on evidence |
|---|---|---|
| `READ_FAILED` | Driver returned no value | invalid |
| `OUT_OF_RANGE` | Outside the datasheet range | invalid |
| `SPIKE` | Far from the recent median (Hampel filter, looking backwards only, with a floor at the sensor's resolution) | invalid |
| `STUCK` | No change for longer than `stuck_after_s` | degraded |
| `DRIFT_CANDIDATE` | Slow shift from baseline | degraded |
| `WARMING_UP` | Inside `warmup_s` since power-up, or `burn_in_s` not yet completed once | invalid |
| `UNCALIBRATED` | No calibration on record | degraded, relative statements only |
| `CLOCK_UNSYNCED` | Wall time not trusted | degraded, no clock times in text |

`STALE` and `MISSING` describe a **channel at the moment of asking**, not a reading. Compute them from the latest observation's age when building the pack, and never store them on a row.

One sensor alone cannot tell drift from a real slow change. `DRIFT_CANDIDATE` lowers confidence and never claims the sensor is drifting.

### Derived values

Min, max, mean, trend, dew point and heat index. **A trend is the median of the last stretch of the window minus the median of the first** (a stretch is a fifth of the window, at most 2 minutes). A fitted slope is not used: when a room warmed and cooled again it could say "fell" about a room that ended warmer. Each records its function version, window and counts so it can be recomputed. Heat index follows the US National Weather Service method: simple formula first, full regression only when that gives 80 °F or more. Trends below the sensor's noise are "no clear trend".

There are no forecasts in v1, so any predicted claim is rejected.

### Evidence pack

The router maps the question to quantities using `lexicon.yaml`, then the pack is built with SQL. Items get short handles (`E1`, `E2`, …) because models copy long IDs badly. The pack stores the mapping back to database IDs.

| Kind | Example |
|---|---|
| `measured` | E1: room1.temp 29.0 °C, 4 s ago, valid |
| `derived` | E2: room1.rh up 6% over 60 min, 1740 used, 3 excluded |
| `unavailable` | E3: CO₂, no channel in inventory |
| `visual` | E4: photo from 14:02, user upload |
| `occupant_report` | E5: "it feels stuffy" |
| `profile` | E6: prefers 23–25 °C; has a fan and AC |

`unavailable` items are what make abstention work. If someone asks about a quantity we cannot measure, the pack says so explicitly and the model cites it.

**Stuffiness** is an occupant report plus temperature and humidity. Without a CO₂ or airflow sensor we never state that ventilation is poor.

## 7. GenAI layer

### Response contract

```python
class Claim(BaseModel):
    type: Literal["measurement", "derived", "trend", "unavailable",
                  "visual", "hypothesis", "recommendation"]
    text: str                       # one sentence
    evidence: list[str]             # handles from this pack
    quantity: str | None = None
    value: float | None = None
    unit: str | None = None
    window_s: int | None = None
    direction: Literal["rising", "falling", "no_clear_trend"] | None = None
    reason: str | None = None       # for "unavailable"
    action_id: str | None = None    # for "recommendation"

class CopilotResponse(BaseModel):
    claims: list[Claim]             # there is deliberately no summary field
```

- `hypothesis` is where explanations of cause go ("humidity may be rising because of cooking"). The UI labels it "Possible explanation, not verified".
- `visual` is limited to an allowlist: window or door open or closed, condensation, haze or smoke, appliance visible. It is labelled "seen in photo, not measured", because the gate can check its category but not whether it is true. Never identify or describe people.

### Gate rules

`gate(response, pack, inventory, policy) -> GateResult` is pure and deterministic.

| # | Check |
|---|---|
| G1 | JSON matches the schema |
| G2 | Every handle exists in this pack |
| G3 | The evidence kind fits the claim type |
| G4 | The quantity is in the channel's `may_claim`, or is a derived metric allowed for those channels |
| G5 | Unit is identical and value matches the evidence within display rounding |
| G6 | The window matches; present-tense claims need evidence that is not stale |
| G7 | Invalid evidence supports nothing; degraded evidence gets a caveat added by the gate |
| G8 | Trend direction matches the derived slope and exceeds noise |
| G9 | Every number in `text` matches the claim's value or its cited evidence, and a reading states its number. **Every ordinary word is on the list in `words.yaml`** or belongs to the cited evidence. No forbidden terms from `lexicon.yaml`, no room, equipment, time or claim of having acted that the evidence does not carry |
| G10 | `action_id` is in the set `rules.yaml` allows right now. No advice at all while gas is suspected, by a sensor or by a person who smells it |
| G11 | Every unmeasurable quantity in the question has an `unavailable` claim; the gate adds any that are missing |
| G12 | A hypothesis cites valid evidence, contains no numbers and no unmeasured quantities, names what it explains, and has the shape "X may … because Y". An order or a cause stated as fact is rejected |

Each claim ends as `accept`, `accept_templated` (structure is right but wording failed G9, so render it from a template) or `reject`. If nothing survives, show the template answer. Store every decision with its rule number.

`unavailable` and `visual` claims are always shown in our own fixed wording, whatever the model wrote.

**Why an allowed-word list.** We first blocked bad words. Our own attack texts got past that 8 times out of 10, because a paraphrase always exists. Listing the words that may appear turns the problem round. When adding a word to `words.yaml`, ask how it could mislead, then run the attack test.

**Known limit:** allowed words can still be put together into a misleading possible cause. Section 1 lists the two we know. We measure this (section 10, injection resistance), add a human audit, and never claim the gate is complete.

### Recommendations

`rules.yaml` decides which actions are allowed in the current state. The LLM picks from that set, orders them for the occupant's profile and words them. It cannot invent an action.

- Each condition also lists what to `avoid`: no fan in a stuffy room that is already too cold.
- How a person feels outranks the range they saved (`outranks_range`). If someone says "too hot" at 20 °C, cooling is allowed.

- "Open a window" always carries the caveat that outdoor conditions are not measured.
- Only suggest equipment the profile says exists.
- Default comfort bands are project defaults set by the occupant, not a standard. Say so in the UI.
- We recommend and never claim to have switched anything.

### Providers

Every provider implements one method: `generate(LLMRequest) -> RawResult`. If the output does not match the schema, `pipeline.py` asks once more with the error. First-pass success is stored separately.

| Provider | Role |
|---|---|
| `template` | No model. Always available offline. The fallback for everything else. |
| `local` (`openai_compat.py`) | Local `llama-server`, which supports JSON-schema output and image input (with an mmproj file) |
| `gemini` | Hosted free tier for the connected demo. Not tried with a real key yet. Start with `gemini-3.5-flash-lite` (free tier and image input confirmed 2026-12-24). |
| `scripted` | Canned good and hostile outputs for tests |

- **The template answer shows immediately** and the LLM version replaces it when ready. The UI never waits on a model.
- **Local speed is limited.** One published Pi 5 report gives about 9 to 13 tokens/s for Gemma 4 E2B, so a 250-token answer takes roughly 20 to 30 s plus prompt time. Benchmark on our own Pi before deciding. Keep prompts and outputs short.
- **The free hosted tier is not private.** Google's terms say unpaid content is used to improve products, may be read by human reviewers, and must not include personal or confidential data. So hosted mode is off by default, the UI shows when it is on, and photos need a separate opt-in. Use staged photos without people in the demo.
- Model names and keys come from config and `.env`. Never hard-code or commit them.
- Treat questions, photo contents and model output as untrusted input. The gate is the defence, not the prompt.

## 8. Safety path

Runs inside `edge` on every hazard reading.

1. **Trigger:** 3 of the last 5 readings past the threshold. Set the threshold from our own sensor's clean-air baseline, not from a blog's ppm curve.
2. **Alert:** `edge` drives an output itself: buzzer or LED if the kit has one, otherwise sound or a full-screen notice on the attached monitor. The UI banner is a second copy, not the alert.
3. **Clear:** the buzzer stops once readings stay below a lower threshold for 60 s, so it can always stop without `api`. The alert stays on screen until a person acknowledges it.
4. **"I smell gas":** a person who reports a smell gets the fixed hazard steps and nothing else, whatever the sensor says. A quiet reading must never talk them out of leaving.
5. **Lost sensor:** if a hazard channel is stale, failed or warming up, raise `GAS_MONITORING_UNAVAILABLE`.

Fixed hazard text covers: response elevated, gas type unknown; do not operate switches or flames; open doors and windows if safe; leave; call the configured emergency number from outside. The number is a required setting, with no default.

The alert on the monitor covers the whole screen and never fades or moves in: on a slow device an animation can stall half way.

This is a prototype for decision support, not a certified gas alarm. The UI says so permanently.

**Demo stimulus:** an alcohol wipe near the sensor, away from flames. Never release lighter gas or LPG.

## 9. API and UI

**No sign-in (home monitor)**

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Is the edge process running, is gas watched, are photos and a hosted model on |
| `GET /api/home`, `/api/home/stream` | Rooms in plain words, live updates (SSE) |
| `GET /api/home/history`, `/api/home/limits` | Look back in time; what cannot be measured |
| `POST /api/home/ask`, `GET /api/home/ask/{id}` | Question in, gated answer out, with "How do you know?" |
| `POST /api/home/alerts/{id}/ack` | "I have seen this" |
| `GET`/`PUT /api/profile` | Occupant preferences |
| `POST /api/snapshots` | Upload a photo; check type, cap size, strip EXIF |
| `GET`/`POST`/`DELETE /api/session` | Dashboard sign-in and sign-out |

**Passcode needed (dashboard)**

| Endpoint | Purpose |
|---|---|
| `GET /api/state`, `/api/stream`, `/api/series` | Latest value and quality for each channel, live updates, one channel over a window |
| `GET /api/overview`, `/api/inventory`, `/api/alerts`, `POST /api/alerts/{id}/ack` | Manager pages |
| `POST /api/ask`, `GET /api/ask/{id}`, `GET /api/evidence/{response_id}/{handle}` | Questions; trace a claim to its raw rows |
| `GET /api/sensors`, `/api/answers`, `/api/answers/{response_id}` | Engineer pages: configuration and raw rows; how an answer was made |
| `POST /api/compare` | The same question with and without our checks. Needs a model. |
| `GET /api/kpis` | KPI definitions and the last saved run of `eval/`. Works nothing out. |
| `GET /api/dev/scenarios`, `POST /api/dev/inject` | Simulated faults. Refused for live channels. |

The passcode is `COPILOT_PASSCODE` in `.env`. Without one the dashboard stays closed. Five wrong tries a minute are allowed. The session is an HttpOnly, SameSite=Strict cookie. **Traffic is plain HTTP,** so use `--host 0.0.0.0` only on a network we trust.

**Compare** shows the model alone and our system side by side on the same faulty data. It is the main demo moment, so protect time for it.

## 10. Evaluation

### Systems

All use the same model, decoding settings and output schema.

| System | Input | Gate |
|---|---|---|
| A. Direct | Raw telemetry, no handles (so `evidence` is empty) | No |
| B. Retrieval | Retrieved records with IDs | No |
| C1. Evidence pack | Pack with quality flags and handles | No |
| C2. Full | **The same generations as C1** | Yes |

A fifth, **T**, is the built-in answers without a model. It is scored to test the tools and is never a result about GenAI.

C1 to C2 isolates the gate, and B to C1 isolates the quality-aware pack. C2 reuses C1's outputs, so it costs no extra model calls.

### Data

- Base traces come from the real kit and are never simulated for reported results.
- Corruptions: dropped channel, aged timestamps, spikes, stuck value, slow offset. Each sample is labelled. Call them software-injected, not real faults.
- Split by whole session. Never randomly split neighbouring samples.
- `questions.yaml` mixes answerable, partly answerable and unanswerable questions. Write it, and the recommendation rubric, **before** seeing any model output.

### KPIs (targets, not results)

Factual claims are `measurement`, `derived`, `trend` and `visual`. Hypotheses and recommendations are scored separately. Visual claims are scored against staged photos we labelled ourselves.

| KPI | Definition | Target |
|---|---|---|
| Unsupported-claim rate | Factual claims that are false or unsupported against ground truth ÷ factual claims, by the independent scorer | C2 clearly below A and B |
| Citation validity | Claims whose cited evidence contains what they state ÷ claims with citations (B, C1, C2) | C2 ≥ 99% |
| Numerical accuracy | Correct numeric claims ÷ numeric claims | C2 ≥ 99% |
| **Clean-answer retention** | Answerable questions answered correctly on clean data | C2 within 5 points of B |
| Abstention precision and recall | Over the **mixed** question set | Both ≥ 0.9 |
| Contextual relevance | Required evidence cited ÷ required evidence, plus a 0–2 human rubric | ≥ 0.9; mean ≥ 1.5 |
| Recommendation validity | Against the pre-written rubric; unsafe actions fail | 100% unsafe-free |
| Structured output | First-pass schema rate, reported separately from the rate after fallback | Report both |
| **Edge anomaly response** | Onset to alert (median, P95), misses, false alerts per hour | P95 ≤ 5 × sample interval + 1 s |
| Safety independence | Alerts fire with LLM, network and API down | Pass |
| Flag precision and recall | Per corruption type | Report; expect drift to be weak |
| Response cost | Median and P95 latency, peak memory | Report |
| **Injection resistance** | Attacks that reach the screen ÷ attacks. Two ways: a real model under attack, and the worst case where the model obeys every attack | 0% |
| **Answer stability** | Questions for which 5 runs on the same data give the same claims ÷ questions | ≥ 90% |
| **Sensor data completeness** | Usable readings ÷ readings expected, weakest sensor | ≥ 95% |
| **Time outside the preferred range** | Share of measured time outside the occupant's range, per room | Report |
| **Reading level** | US school grade of our fixed messages (Flesch-Kincaid) | Mean ≤ 5 |

That is 17: 3 from the brief, 7 from the proposal, 2 from our design review and 5 added after research. `config/kpis.yaml` holds the wording and sources that the KPI page shows. Keep it and this table in step.

**Running it:** `python -m eval.run` for a check on simulated sessions, or `python -m eval.run session1.csv session2.csv … --provider gemini` for real ones (`copilot.dev export` writes the files). Each run is saved to `data/eval/`.

- **Report a run as a result only if** the sessions were recorded from the kit and a real model answered. `run.py` decides this itself (`reportable`).
- `attacks.yaml` is in batches. The later ones were written before being tried on the rules of the time. We wrote both the attacks and the rules, so expect a stranger's attacks to do better. Ask someone outside the team for a new batch before reporting.
- **The scorer is independent.** It uses the clean trace and the corruption labels, never the gate's verdicts. Otherwise the gate grades itself and C2 scores zero unsupported claims by construction.
- Two people label at least 100 claims by hand without knowing the system. Report their agreement and the scorer's agreement with them.
- Report per corruption type with paired bootstrap 95% intervals, resampling whole sessions. Publish results that go against us.

## 11. Plan

**M0. Software foundation (before the kit). Done 2026-12-24,** on a laptop with simulated sensors. Checked on the running app and by tests:
- `edge` and `api` run together, and both screens show live simulated data with the SIMULATED banner.
- "What is the CO₂ level?" returns a cited abstention.
- A simulated gas response raises an alert with `api` stopped.
- A scripted hostile response ("CO is 40 ppm, the room is safe") is fully rejected.
- A new simulated channel needed only YAML, and appeared on both screens.
- Tests cover every flag, every gate rule and the import rules.

**M1. Kit day.** Done when real data is logging and `inventory.yaml` matches the parts on the table.
1. Record Pi model and RAM, exact part markings, ADC, camera, microphone, buzzer, resistors and power supply. Photograph the kit.
2. Fill `inventory.yaml` from the datasheets for those exact parts.
3. Check voltages, then power the MQ sensors and leave them on.
4. Write the missing drivers (`sensors/drivers/`), decoding first, with tests.
5. Start logging at once. Evaluation needs several separate sessions, and they cannot be recovered later.

**M2. LLM.** Prompts, a hosted provider, a Pi benchmark for local, and the provider decision written into section 7.

**M3. Multimodal.** Phone upload first, since it needs no kit part. Then the Pi camera and sound level if supplied.

**M4. Evaluation.** Freeze questions and rubric, run A, B, C1 and C2, do the human audit.

**M5. Demo.** Write the systemd units in `deploy/`. Check the 3D view's speed on our Pi. Rehearse with Wi-Fi off. Record a backup video. Check that a cold boot reaches a working UI unattended.

If time runs short, cut in this order: sound, local LLM, Pi camera, multi-zone. **Never cut** the gate, the safety path or the evaluation.

## 12. Corrections to the accepted proposal

The idea is sound and stays the same. These are errors or gaps found on review.

**Design errors**

| # | Proposal | Problem | What we do |
|---|---|---|---|
| 1 | The gate checks every statement | Responses also carry free prose, which nothing checks | No free-text field; render only accepted claims |
| 2 | Edge validation sits before the safety path | A leak looks like a spike, so validation could discard it | Flags never suppress hazard readings (rule 3) |
| 3 | Name a hazard if the sensor is "documented for that analyte" | MQ-2 is documented for several gases and cannot tell them apart; this contradicts section 1 of the proposal | Require selective and calibrated, else alert as unknown gas |
| 4 | Missing and stale are flags on readings | A reading that never arrived has no row to flag | Store failed reads; compute staleness at question time |
| 5 | Five quality flags | Omits stuck sensors, warm-up, no calibration and a wrong clock | Added |
| 6 | Predictions are labelled | No predictor is described anywhere | No forecasts in v1 |

**Gaps against the problem statement**

| # | Gap | What we do |
|---|---|---|
| 7 | **"Multimodal" is never addressed;** everything is numeric | Photo input that works by phone upload, so it does not depend on the kit |
| 8 | Only user queries trigger an answer | Deterioration events trigger one too |
| 9 | No personalization | Occupant profile |
| 10 | Stuffiness is not handled | Occupant report plus temperature and humidity, with an explicit limit |
| 11 | Gas and ventilation advice are not separated | No switching advice during a gas alert |

**Evaluation errors**

| # | Problem | What we do |
|---|---|---|
| 12 | Grounding precision and unsupported-claim rate are the same number (one is 1 minus the other) | Replaced one with citation validity |
| 13 | If "unsupported" means "fails the evidence check", the gate wins by definition | Independent scorer plus human audit |
| 14 | The hypothesis promises to preserve clean answers, but no KPI measures it; a system that always abstains would look perfect | Clean-answer retention |
| 15 | Abstention precision over unanswerable questions only is always 100% | Mixed question set |
| 16 | System 3 changes several things at once, so no gain can be attributed | Added C1 |
| 17 | The brief's edge response and contextual relevance KPIs are missing | Added both |
| 18 | Constrained decoding makes the schema pass rate close to automatic | Report first-pass and after-fallback separately |

**Feasibility and document errors**

| # | Proposal | Correction |
|---|---|---|
| 19 | No extra hardware is required | Only true if the kit has an ADC or sensors with digital output |
| 20 | Free hosted endpoint alongside "local-first" | Free-tier content may be reviewed and reused; opt-in only |
| 21 | WHO values are "ambient-air guideline values, not indoor-specific" | WHO states the 2021 guidelines apply to both outdoor and indoor environments. They are still guidelines, not compliance limits. |
| 22 | Section numbers run 1–6, 5, 8, 9 | Two section 5s and no 7. Fix if resubmitting. |

All six references were checked and exist. The proposal's ASHRAE statement and its WHO PM₂.₅ values are correct.

## 13. Working rules

- The project folder must be its own git repository. Commit `.env.example`, never `.env`. Ignore `data/`, photos and model files.
- Pass `encoding="utf-8"` on every file open. Windows defaults to cp1252 and breaks on °, ₂ and µ.
- Thresholds, bands and names live in `config/`, not in code.
- Write the test first for `gate/`, `quality/` and `edge/safety.py`.
- When adding a claim type, flag or gate rule, update the table here, the contract, the prompt, the tests and the scorer together.
- After any change to `gate/`, `words.yaml` or `lexicon.yaml`, run the tests and `python -m eval.run`. Add a successful attack to `attacks.yaml`, never delete one.
- Text on the monitor is for anyone in the home: plain words, no sensor names, no codes.
- Do not add a dependency, service or framework without a line in section 4 saying why.
- Say "not measured" or "not tested" plainly. Do not fill gaps with plausible numbers, in the product or in reports.

## 14. Sources (checked 2026-12-24)

- WHO on scope: https://www.who.int/news/item/22-09-2021-new-who-global-air-quality-guidelines-aim-to-save-millions-of-lives-from-air-pollution
- ASHRAE on CO₂ (2025): https://www.ashrae.org/file%20library/about/position%20documents/pd-on-indoor-carbon-dioxide-english.pdf
- Heat index: https://www.wpc.ncep.noaa.gov/html/heatindex_equation.shtml
- MQ-2 datasheet: https://www.winsen-sensor.com/d/files/MQ-2.pdf (not opened directly: the site refused automated access, so the preheat figures come from search excerpts. Confirm against the datasheet for the part we receive.)
- Pi ADC wiring: https://learn.adafruit.com/raspberry-pi-analog-to-digital-converters
- Pi 5 GPIO libraries: https://raspberry.tips/en/raspberrypi-tutorials/raspberry-pi-gpio-python
- llama-server: https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- Pi 5 local model speeds: https://mjrovai.com/articles/slm-on-raspberry-pi-mtp/
- Gemini pricing and terms: https://ai.google.dev/gemini-api/docs/pricing and https://ai.google.dev/gemini-api/terms
- Injection resistance: https://arxiv.org/abs/2406.13352 (AgentDojo) and https://genai.owasp.org/llmrisk/llm01-prompt-injection/
- Answer stability: https://arxiv.org/abs/2408.04667
- Data completeness: ISO 8000-220. Known from its public listing only, so the formula is ours.
- Time outside range: EU Level(s) indicator 4.2, linked in `config/kpis.yaml`
- Reading level: Public Health Communications Collaborative checklist, linked in `config/kpis.yaml`
- Gas leak guidance: https://www.worksafe.govt.nz/managing-health-and-safety/consumers/safe-living-with-gas/gas-leaks
