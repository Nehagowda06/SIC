# Design: Evidence-Grounded Indoor Climate & Safety Copilot

Team AVEXA, Samsung SIC hackathon. This file is the source of truth for the project.

- **Precedence:** this file, then the code, then the accepted proposal PDF. Where this file and the proposal differ, section 12 says why.
- **If code and this file disagree, stop.** Work out which is right and fix the other in the same change.
- **Update section 1 at the end of every working session.**

## 1. Current state

| Item | Status (2026-12-30) |
|---|---|
| Code | **M0 is done on a laptop with simulated sensors:** both processes, home monitor with a black low-energy screen, temperature control (simulated equipment only), messages to the manager, a dashboard for several homes, gate, evaluation tools. The test suite passes. **Four sources of readings for each home** (section 2) and the **container for the online version** work too. Since 2026-12-27 it is online: https://avexa-copilot.onrender.com. **Virtual Raspberry Pi 4 boards** (`lab/`), offers that the tenant allows, and a week of room history were added after that. All six were opened through their public links on 2026-12-28 and run against the app on a laptop: every sensor arrived, and relays switched after a yes. **Our own network says how sure we are of each reading, and tenants can turn on Auto** (both 2026-12-28). On the same day the dashboard was cut from 12 pages to 7, and 8 KPIs about the whole system were added. On 2026-12-29 the Engineer side was rebuilt as six pages (eleven since the smart building phase), and the KPIs left the app: they are for the judges, not for people who run a building. A subtitled video of the whole app is in `docs/demo.mp4` (15 minutes, simulated sensors), and in three parts. GitHub does not play videos from a repository, so the README links the parts through jsDelivr, at a fixed commit. |
| Hardware kit | **Seen in the team's photos, 2026-12-25:** Raspberry Pi 4 Model B (4 GB), DHT11 module on 3 wires, Waveshare 800 × 480 HDMI touchscreen (LCD), 32 GB microSD card. **From the lab's stock list, 2026-12-26, we took one MQ-2 module,** plus resistors, a breadboard and wires. **We have no buzzer and no HDMI cable:** the board we got as a buzzer is a sound sensor. It is on the virtual kit, and not yet on the real one. So the Pi is set up over Wi-Fi, any browser is its screen, and the alarm sound goes to the headphone jack. The list has no ADC or camera. `config/inventory.yaml` and `deploy/README.md` cover the parts. They were rehearsed on a laptop with stand-ins for the wires. Nothing of ours has run on the Pi yet. |
| LLM | **Our own model is trained and answers in the app on a laptop,** with simulated sensors. On 120 questions about homes it had not seen, every answer had the right format, the gate stopped no statement, and it gave 97% of the facts we wanted (`training/README.md`). Not run on the Pi. **Gemini (`gemini-3.5-flash-lite`) was tried with a real key on 2027-01-02,** with simulated sensors. Our request was refused at first (error 400), so nothing would have worked. Now most answers take 1 to 10 s (the slowest 25 s, with a photo), its format was right every time, and the gate replaced or removed what did not hold. The KPIs were not measured with it. **The online version has used it since 2027-01-02,** with photos: five questions and one photo were tried there. |
| Results | **25 KPIs, measured on simulated sensors with real answers of our own model** (`KPIS.md`). 18 of 20 goals are met. Not met: numbers when a sensor lies unnoticed (50.4%), and warnings about wrong readings (65.1%, the goal is 80%). The network before warned about 84.3%, but also about 59.4% of the right readings, now 29.0%. We kept the goal. The run of 2026-12-30 was on battery for a part and the laptop slept in between, so its answer times are longer than before. Advice and broken air conditioners were fixed on 2026-12-29, and then also held on 12 new simulated sessions (336 pieces of advice, 24 broken air conditioners). Nothing has been measured with real sensors, and nobody has rated an answer. |

**The smart building phase (2027-01-02, on `main` and online, and not on `feat/m0-foundation`), with 69 KPIs of its own in `KPIS.md` (37 of 50 goals met):** the app investigates faults by itself, proposes work orders that a person approves, checks if a repair helped, and exports the building in Brick. On 200 simulated faults its first cause was right in 97.5%. It also finds faults in **central air units**. On a simulated year that it had never seen, F1 was 0.721, against 0.515 for a plain alarm. **On 40 days of real units in laboratories it was worse than the plain alarm** (0.651 against 0.714). We own no such unit: the app can only show a recording. It also reads **electricity meters**, forecasts the next 24 hours and says when something seems to stay on. On 901 London homes that it had never seen, its hourly error was 26.0% lower than with last week's values. It found 82.9% of the 100 W loads that we added in software. No meter is connected either: the app shows recordings, and no saving has been measured. It also searches **manuals** and quotes them word for word, with the page. On 42 manuals that it had never seen, the right page came first in 79.2% (goal 90%, not met) and was among three in 92.2%. It refused 96.0% of the questions about another manual, but only 72.3% when ten manuals were searched at once. And it takes **spoken questions**, turned into text on our own machine. On speakers it had never heard, 11.9% of the words were wrong with a near microphone (goal 10%, not met), 22.8% from across the room, and 2.8% for Indian speakers who read aloud. No real person has asked it our questions. It imports **building models (IFC) and pictures of floor plans**. On 14 public models that it had never seen, 98.8% of the rooms with a known size came out right, and one of the 14 could not be read at all. In pictures, only 61.1% of the rooms were found with one tap each (goal 95%, not met), so a person checks every plan. It can also **read sensors over the networks of a building** (BACnet and Modbus), and has no command that writes. In recordings of real devices it read all 2,697 values as another library did, and of 12,145 values from practice devices on bad networks none was wrong. No real device has been connected. It warns when an air conditioner **gets weaker over the months**. On 16 office rooms that it had never seen, 85.9% of the wear that we added in software was noticed before half of the strength was gone. But with nothing added it still warned 2.13 times a year and room (goal 0.5, not met), and it never says how long something will last. **Cameras in shared places** notice when something is new or gone, without recognising people. In 200 photographed places that they had never seen, they noticed 94.8% of the changes that we made in software, and were wrong in 1.5% where only the light was new. No picture was kept while somebody stayed (0 of 262). When the app names the thing, it is right in only 74.0% (goal 90%, not met). No real camera has been connected. **Microphones beside machines** notice when a fan or a pump sounds different, and store no sound. On 8 public machines that they had never heard, they noticed 93.8% of the broken ones, and were wrong in 0.8%. But another machine that keeps running nearby is reported too (78.9%), and nobody knows yet how often they are wrong in a month. No real microphone has been connected. A **language model on our own machine puts the findings of an investigation into sentences**, and each sentence is checked against them. On 150 made-up or simulated investigations nothing false was shown, but only 78.7% kept the sentences of the model (goal 80%, not met), and the others got our own words. 7 of 34 new trick sentences first got through the checks, and are stopped now. Our own small model cannot do this, so it needs a second model (Qwen3.5-2B), and nobody has rated if the sentences help. **In simulated homes only, Auto can plan a day ahead** by weather and price. In 9 periods of two weeks in simulated buildings it cost 17.0% less than today's Auto, but 4.1% more than the control those buildings come with (goal 13% less, not met), with less discomfort than both. In one run it heated a house that was too warm. That is fixed, and real equipment is refused. **The copilot was tried in 17 real incidents, rebuilt in simulated homes** ([INCIDENTS.md](INCIDENTS.md)). In the first 11, only 14 of 31 critical moments got the right steps at the first try. After repairs, 7 other cases got 20 of 20, but we wrote their questions ourselves. Of 103 messages about a danger that another model had worded, 76 got the right steps at the first try, 19 more only the number to call, and 6 nothing. The plan, the sources and what is still missing are in [UPGRADE.md](UPGRADE.md).

Known weaknesses, found by our own tests:

- **Our own network misses many wrong readings.** In rooms it had never seen, about 24% of really wrong readings still got "Quite sure", and 47% got "Not sure" (`training/README.md`). The faults were added by software. Nothing is known yet about our own DHT11.
- **After a big sudden change, readings are often "Not sure" for a while,** mostly in the first minute. Advice then waits. That is on purpose: one sensor cannot tell a fault from a real leap.
- **With many homes on one computer, an alert can take longer to show on the dashboard.** With 25 homes on a laptop, half showed within 1 s and the slowest took 1.9 s. The alarm in the home itself does not wait for this.
- **Our gate stops all 60 of our attack texts,** also when a model obeys them completely. That flatters us: we fixed the rules against 37 of them. The last 24 were written first and then tried. One got through ("Last night the living room was 21.2 °C"), and is closed now. An earlier new batch got 3 of 6 through. A stranger's texts may do better.
- **The MQ-2 only says above or below one level that we set by hand.** The Pi cannot read its analog pin without an ADC. So there is no amount and no trend, and the level is as good as our setting. The app cannot tell a gas release from a lost wire: both raise the alert.
- No human has rated or audited any answer yet.
- **About one message in four about a danger is not understood at the first try,** when somebody else words it. Most of those then show the number to call. Some harmless sentences get steps, such as "I am breathing heavily after my workout".
- **We only notice what our word lists contain** (`config/lexicon.yaml`). On 2026-12-29 the app understood only 3 of 40 new sentences about someone ill, gas or fire. After we widened the lists, 21 of 40 other sentences and then 14 of 21 got the right steps at the first try. All 101 do now (`tests/fixtures/emergencies.yaml`), but new ones will still be missed. So every question the app does not understand is answered with the number to call. Besides English there are only a few Hindi words. We wrote the lists and the sentences. No doctor or fire officer has checked the steps.
- **Long answers from our model are slow.** On an i5-11320H laptop, half came within 6 s, 1 in 20 took over 30 s, and `llama-server` used up to 2.6 GB of memory. Expect a 4 GB Pi to struggle, so run the model on the laptop.
- **All homes run on one machine for now.** A gas alert still sounds only where its edge process runs, so a real home needs its own Pi, with a speaker or buzzer. A Pi can send its readings to a dashboard elsewhere (`copilot.relay`), but this was only tested with a stand-in, not a Pi.
- **Anyone can send made-up readings to a virtual board's side of a home,** because boards meet the app at a public MQTT server. They are labelled as simulated and never reach the real side. The free lab site and that server are not ours: if one is down, the virtual boards do not work, and the rest does.
- **The room history is only as safe as its database.** On Render's free plan it is deleted 30 days after it was made, without a backup.
- **The online version is open to anyone with the link,** real homes included, and its passcode is on its sign-in page. In a test on a laptop, with a tenth of a processor, a start takes about 60 seconds, and then a page answers in less than 0.1 s.
- **Without a speaker or buzzer, the Pi's gas alert is silent.** It shows on the web pages, so it then depends on the api process.
- The black screen lights 3.4% of the pixels in screenshots. We have not measured power. **Our screen is an LCD, so black alone saves almost nothing.** Its manual gives about 490 mA with the backlight on and far less with it off. The backlight has a switch on the back of the screen, and we have no software control of it.
- **In the team's own test script, 7 of 10 DHT11 reads failed** and the old value was printed again. Our driver uses the kernel instead and stores each failure. How often it fails on our Pi is not measured.

Open questions, in the order they block work:

1. Which GPIO is the DHT11's data wire on? (`config/inventory.yaml` assumes 4.)
2. Has the MQ-2 been powered for 48 hours? Until that is recorded, no gas alert can sound in the real home.
3. By 2027-01-03 we submit the repository (it was 2026-12-29, and was extended). There is no live demo. After the last push, press **Manual Deploy** on Render: the service follows the branch `main`, and does not update by itself.
4. How can a real air conditioner be controlled (relay, infrared, network)?
5. Do the rules allow a hosted model during judging, and may the online version use one?

## 2. What we are building

A Raspberry Pi watches a room with whatever sensors the kit provides. When conditions deteriorate, or when someone asks, a multimodal GenAI model explains what is happening and recommends actions. Every factual statement shown to the user must trace to sensor evidence. When the evidence is missing or bad, the system says what it cannot establish and why.

**Our contribution** is the claim-to-evidence contract, a measured sureness for each reading, and the measured effect of enforcing both. It is not a new language model, agent or control algorithm.

**How the brief maps to the build**

| The problem statement asks for | Where it lives |
|---|---|
| Multi-sensor telemetry on a Pi | `sensors/`, `edge/`, `store/` |
| Captures ambient room conditions; multimodal | Photo from Pi camera **or phone upload**, optional sound level (section 7) |
| Triggered on deterioration or on request | `events` table (automatic) and `POST /api/ask` (on request) |
| Natural-language explanation | `evidence/` → `llm/` → `gate/` |
| Personalized AC/HVAC/ventilation recommendations | Occupant profile + `rules.yaml` + `actions.yaml` |
| Instant emergency hazard summary | Fixed template from `edge/`, with no LLM in the path |
| Building management and copilot UI | Two screens, below. One dashboard for several homes. |
| KPIs: relevance, structured output, edge response, bonus | Section 10 |

**Two screens, for two kinds of people**

| Screen | For | Access | Shows |
|---|---|---|---|
| **Home monitor**, `/` | The tenant | No sign-in. With several homes, a screen is connected once with a code. | The home in 3D, each room in plain words, set the temperature, questions, photo, preferences, tell the manager, gas alert. Nothing technical. |
| **Black screen**, `/#off` | The same, when nobody uses it | The same | Comes after 2 minutes or from the power button: temperature, + and −, tell the manager, smell report. True black, nothing moves. A gas alert replaces it at once. |
| **Dashboard**, `/dashboard/`, **Manager** | Building manager | Passcode | **Homes** (urgent first; open one for its rooms, a question, its alerts), **Messages**, **Modes** (where readings come from), **Tenants** (screens, new tenant) |
| **Dashboard**, **Engineer** | Whoever looks after the system | Same passcode | **Faults**, **Sensors**, **Trends**, **Equipment**, **AI**, **System**: see below. No KPIs: those are in `KPIS.md` and the video |

- **The Engineer side** is split as building control systems split it: ranked alarms, a list of points, trends, equipment, and the state of the system. The AI is our own addition.

  | Page | Answers |
  |---|---|
  | **Faults** | What must be fixed, in 4 levels: people are less protected, not working, in doubt, to do later. Each with its usual causes and what to check, in order (`config/faults.yaml`) |
  | **Work** | What the app found out about each fault, and what a person should do. Approve, decline, or say what it was |
  | **Sensors** | Live readings room by room, as on an instrument panel: short name, number, unit, accuracy, age, and the calculated dew point. Below, every sensor of every home: value, state, share of usable readings in the last hour, service log. A home opens its live values, checks, wiring and raw rows |
  | **Trends** | Each quantity over 10 minutes, 1 hour or 6 hours, with the tenant's range, the alert level, each failed reading, and when the equipment ran |
  | **Equipment** | What each unit does and why, run time and starts in the last day, whether it got weaker, history. Nothing can be switched here |
  | **Manuals** | What the documents of this building say, with the page. Staff add and remove PDFs |
  | **Plans** | Building models and floor plans: rooms, sizes, equipment, and which rooms are ours. Staff put one to use |
  | **Cameras** | What changed in the shared places of the building. Staff turn each camera on or off |
  | **Sounds** | Which machines sound different than usual, and in which tones. Staff turn each microphone on or off |
  | **AI** | Which models answered, how fast, what the checks stopped, how each answer was made, and the same question with and without our checks |
  | **System** | Edge processes, clock, storage, links, screens, settings in force |

  One cause gives one fault: a board that is off, or an edge process that stopped, does not also list each of its sensors.
- **Investigations** (`api/investigate.py`, `api/work.py`, `config/causes.yaml`). Every 20 seconds the `api` process looks at the faults of each home. One that lasts for two looks is investigated by up to nine specialists: the sensor, the equipment, the central air unit, the electricity meter, the strength over the months, the camera, the microphone, the rest of the building, and earlier repairs. They only read, and each finding names its readings. The causes are ranked by fixed weights, and no language model takes part in that.
  - **Afterwards a model may put the findings into sentences** (`llm/findings.py`, `gate/findings.py`, section 7). It can only choose, join and shorten them. It changes no cause, point, step or date, nothing waits for it, and our own words stand there until it is done or when it fails.
  - The result is a **work order that a person approves**, declines, or marks as done with the cause they found. No order can be approved while gas is suspected in that home.
  - After a repair the app looks again. Only repairs that it saw work count for later faults. Equipment must have run again first. Simulated homes never teach real ones.
  - It has no way to set, switch or acknowledge anything, and is not in the safety path.
  - A declined order comes back only after the time that its level gives for the work (`due_h`), if the fault is still there.
- **Central air units** (`quality/air_unit.py`, `api/air_units.py`, `config/air_unit.yaml`). The published rules of NIST check if the air in front of and behind each part fits the valves and dampers, over the last day of the unit. A rule must be broken for an hour without a break.
  - The page Equipment shows the unit's points and the broken rules, and a fault goes the same way as any other: investigated, proposed, approved, checked. A repair counts only after a whole day of the unit in which it ran.
  - It only reads. No unit can be set or switched. It says "no rule was broken", never that the unit is fine.
  - Its quantity, `air_unit_point`, leads to no question, so the air in a duct never becomes an answer about a room.
  - `config/homes.air-unit.yaml` shows one from a recording (LBNL, CC BY 4.0). It is not in the usual homes or the online version.
- **Equipment that gets weaker** (`quality/wear.py`, `api/wear.py`, `wear` in `rules.yaml`). After an hour of rest and half an hour of running, the `api` process stores how far the room moved. The first 40 such runs say what is usual. When the middle one of the last 6 is a quarter weaker, that is a fault of level 3, with an investigation and a work order.
  - It says "weaker". It never says what is worn for sure, or how long it will last.
  - Where the runs differ too much, or the thermometer is too coarse, it says that it cannot judge.
  - A repair counts after 6 good runs on later days, and then "usual" is learned again.
  - Only the date of a run is stored, not the time. The list is about the equipment and stays for a new tenant.
  - It is never evidence for an answer, and tenants do not see it.
  - `config/homes.wear.yaml` shows a recording (CU-BEMS, CC BY 4.0), with wear that we added. It is not in the usual homes or the online version.
- **Electricity** (`quality/energy.py`, `api/meters.py`). A meter counts kWh upwards, and the `api` process stores what it counted in each full hour. An hour without a reading at both ends stays unknown.
  - **Forecast** of the next 24 hours with a range, from the meter's own last four weeks. It needs 14 known days, and says how many are missing. It knows no weather. A forecast is shown as one, and **is never evidence for an answer**.
  - **Something seems to stay on:** the use in the three quietest hours was clearly higher for three days than in the three weeks before. It stays on the list until a day is back below that limit. The meter cannot say what it is, or if it is needed, and the app says so.
  - **A home's own numbers stay in that home,** because they show when people sleep or are away. Only its own screen has the page Electricity. Staff see whether the meter answers. A new tenant sees nothing from before, and the stored hours are deleted.
  - A meter marked `shared`, for the whole building, is on the page Equipment. There a load that stays on becomes a fault, an investigation and a work order. A repair counts only after a whole day, from midnight to midnight.
  - While gas is suspected in a home, its screen gives no hint to look for something that is on (rule 9).
  - No question leads to the counter yet. `config/homes.energy.yaml` shows two recordings (London, CC BY 4.0), with a load that we added. They are not in the usual homes or the online version.
- **Manuals** (`api/library.py`, `evidence/manuals.py`, `config/manuals/`). Staff add PDFs, and say for which home and equipment, and if tenants may see them. The app reads the text in a process of its own and keeps it page by page.
  - An answer quotes one passage word for word, with document and page, and says that it may not be about this equipment. When it is not sure enough, it says that it found nothing, and names the page that comes closest.
  - It looks only for questions on how to do something, or that no sensor can answer. **Never while gas is suspected, for a smell, a fire or an illness, or for a question about a person.** Those keep their fixed answers.
  - A work order names the pages about its two best causes, only from documents about that equipment. A page never changes the order of the causes.
  - **No language model gets the text of a document,** because a document could hold orders for it.
  - In the open demo nobody can add or remove one, because its passcode is public. One guide of the US EPA (public domain) comes with the app.
- **Spoken questions** (`api/voice.py`, `shared/voice.js`), on the home monitor and on the dashboard. A speech model on the same machine writes down what it heard. The text then goes the same way as a typed question, so all rules hold.
  - **No sound is stored,** and none is sent to an online service. The microphone is on only after a tap, and stops after 1.6 s of silence or 20 s.
  - When it is not sure, the person sees the words first and sends them. **A report of gas, fire or illness is asked at once,** also when it is not sure.
  - Speaking alone switches nothing unless Auto is on. Otherwise an offer needs a tap on its button (rule 12).
  - It listens for the words of a home and of an emergency a little more, from `lexicon.yaml`.
  - Without a speech model there is no button. So it is off in the online version.
  - A browser gives a page the microphone only over https or on the same machine. On other phones the button opens the phone's own recorder.
- **Plans** (`api/plans.py`, `api/ifc.py`, `api/sketch.py`). Staff add a building model (IFC) or a picture of a floor plan, look at what the app made of it, and link its rooms to ours.
  - **Nothing changes before a person presses "Use this plan".** Then the linked rooms get their real shape in the 3D view, and floors, rooms and equipment go into the building model. A plan in use cannot be changed.
  - A plan never touches the inventory, a sensor, a limit or a switch, and is **never evidence for an answer**.
  - From a model we take rooms, sizes, equipment, doors and windows, and work out which rooms are neighbours. The app lists what is odd, such as rooms that overlap.
  - In a picture a person gives one known length and taps each room, and the app follows the walls. Where that goes wrong, they draw a box.
  - A home's screen gets the shape of its own rooms only. In the open demo nobody can add or change a plan.
- **Sensors on the building's networks** (`sensors/network.py`, `sensors/drivers/bacnet.py`, `modbus.py`). Room controllers and meters are ordinary sensors, listed in the inventory.
  - **The two drivers hold only the commands that read,** and a test watches what is sent. Never add one that writes. Control needs its own design, with rule 12.
  - Only addresses inside a building, as numbers. **Never a gas or smoke sensor** (rule 2).
  - When a controller says that a point is faulty, overridden by hand or out of service, its number is not a reading. An answer in doubt is thrown away.
  - A device that is silent is one fault, and a point without a usable value is another, with what the device said. Both are investigated.
  - `config/homes.network.yaml` shows both with **practice devices** (`lab/devices.py`). Those have drivers of their own, so their readings always say simulated.
- **Cameras in shared places** (`api/cameras.py`, `api/eyes.py`, `quality/view.py`, `config/cameras.yaml`). They notice when something in a corridor or a machine room is new, gone or moved and stays so, and when the camera itself cannot see. Both are faults, and are investigated.
  - **No recognising of people, and no counting.** The app asks one thing about people: may somebody be there? Then it waits, and no picture is kept. Two checks look for them, a picture model and small movements, and either is enough. They can fail, so never point one at a place where people sit or sleep.
  - **Only in shared places.** An entry needs `shared: true` and `people_told: true`, and never lies in a home. Every camera is off until staff turn it on, and every tenant's screen says where one is and if it is on.
  - Only the middle value of 12 pictures is ever kept, so whoever walks past is not in it. The two pictures of a change are deleted after 72 hours. The normal view stays until staff start again.
  - Pictures never leave our machine, and never reach a language model or a tenant. The models run here.
  - The picture model may only pick a name from a short list. It is shown as "the picture model takes it for ...", and never as a fact: about 1 in 4 is wrong. It is **never evidence for an answer**.
  - **It is no alarm** for fire, gas or burglars, and not in the safety path. In the open demo there are no cameras at all.
  - A camera is only asked for pictures, never moved or set. Addresses inside the building only. Its login stands in `.env`.
  - `config/homes.camera.yaml` shows one that plays photographs, into which we put a backpack. It is not in the usual homes or the online version.
- **Microphones beside machines** (`api/sounds.py`, `quality/sound.py`, `config/sounds.yaml`). They notice when a fan or a pump in a shared place sounds different than it usually does, and when the microphone hears nothing. Both are faults, and are investigated.
  - **No sound is stored.** A microphone is open for 10 seconds every 10 minutes. Of each recording only 64 numbers stay: how strong each tone was most of the time. Nobody can hear from them what was said.
  - The first 200 recordings of the running machine say what is usual. Then the newest 24 are judged together, because one alone says little. Recordings of a standing machine are left out.
  - The app says what it heard: louder, which tones, a new tone. **It never says what is broken,** and another machine that starts nearby is reported too. A person listens, and can press "This is normal now".
  - The same rules as for cameras: only in shared places, with `shared: true` and `people_told: true`, off until staff turn it on, named on every tenant's screen, and not in the open demo.
  - It is **no alarm**, not in the safety path, and never evidence for an answer.
  - `config/homes.sound.yaml` shows one that plays recordings of a real fan (MIMII, CC BY-SA 4.0). It is not in the usual homes or the online version.
- **The building model** (`api/twin.py`) is the inventory as a graph, with the plans in use, and can be downloaded in Brick 1.4.
- **Modes: where readings come from, for each home.** The manager chooses one of four on the Modes page, for one home or all. The server keeps it, so every screen of that home follows, wherever it is.

  | Source | Readings | Who changes them |
  |---|---|---|
  | **On-screen demo** | simulated | Only the tenant's own screen: temperature, humidity, a gas alert, a failing sensor (`config/demo.yaml`) |
  | **Virtual kit** | a simulated Raspberry Pi 4 with only the parts we own | Whoever has that board open |
  | **Virtual full scale** | the same with the best set of parts we would build | Whoever has that board open |
  | **Real sensors** | on this machine, or sent by a Pi | Nobody |

  - The dashboard watches, and has no way to change a tenant's values. Silent sensors show as "Not known", never as a simulated value.
  - Each source has its own database, so readings, messages and answers never mix. In this file, "Demo" is the first source and "Live" the last.
  - **A real gas alert takes its home to Real sensors by itself,** and it cannot go back before the alert ends.
- **A tenant's own address,** `/tenant/<home>/`, needs no code. Signed-in staff can open it for homes on Demo. With `--demo`, the online version, anyone can, on Live too. Never use `--demo` where people really live.
- The server checks access on every request (`api/access.py`). Hiding a button is never the only protection.
- **Residents' questions stay private.** The dashboard counts them but never gets their text. The monitor cannot read dashboard questions.
- **A screen shows only its own home.** Its code works once, for 10 minutes. The server keeps only a hash of the screen's token.
- **Messages are not questions.** A tenant sends one on purpose, and it carries the readings of that moment. Notes between staff never reach the tenant.
- A gas alert or a reported smell in any home shows on every dashboard page.
- **The same trouble in two or more homes at once** is said on the Homes page, because its cause is then often outside them.
- **Equipment that runs without helping** is said to the tenant and the manager (`policy/needs.py`, `NO_HELP`). Only the time it really ran counts, so Auto's short pauses do not hide it.
- **New tenant** deletes the last tenant's questions, messages, photos, preferences and set temperatures, and disconnects their screens. The manager types the home's name to confirm.
- **Every action ends with a small pop-up** that says what was done, or why not (`done` and `toast` in `shared/ui.js`). A new button needs one too.
- The look follows common smart-home panels. No other company's logo, product name, icon or font is used: we drew the icons.
- **An alert tells the tenant what to do and the manager what is happening.** The safety steps show in the home only. The dashboard gives the home, the room, the time and what the sensor did (`policy/hazard.py`, `what_happened`).
- **The copilot can offer to set or switch something,** and does it only after the tenant says yes, or at once inside the saved range when Auto is on (`api/proposals.py`, rule 12).
- **How sure.** Every temperature and humidity says "Quite sure", "Fairly sure" or "Not sure", with the range in which the true value most likely lies. This comes from our own network (section 6), never from a language model.
- **Ask me, or Auto,** in the tenant's settings. With Auto the edge process keeps each room in the range the tenant saved, without asking each time (`edge/auto.py`, rule 12). It is off until the tenant turns it on, and only the home's own screen can do so.
- **Planning ahead** (`edge/ahead.py`, `quality/ahead.py`, `config/ahead.yaml`), for a control with `plan_ahead: true`. Auto then learns what the room does, and plans when to run over the next 24 hours, for the least money within the saved range.
  - **For simulated equipment and simulated sensors only.** The edge process refuses to start otherwise. Before anything real, it needs its own test and a team decision.
  - It is part of Auto, so the same yes and the same range hold, and rule 12 too. The thermostat still does the switching, and holds everything while gas is suspected.
  - Today's Auto takes over when a reading is doubted, when there is no good plan, or when the room is 0.5 °C outside the range. A room that is too warm is never heated, whatever the plan says.
  - The tenant sees the plan on the page of Auto, as an expectation with made-up prices. It is **never evidence for an answer**.
  - `config/homes.ahead.yaml` shows it with a made-up room (`drivers/house.py`). It is not in the usual homes or the online version.
- **Look back** is a bar of one hour, and with a history database also of a day or a week. Each point has the colour of the temperature at that time, for the room on show or the average of the home. Grey means not known. Moving it shows the rooms as they were.
- Residents and staff each confirm an alert for themselves. One never clears it for the other.

**Not in scope for v1:** drivers for real air conditioners (the interface exists, only the simulated one is written), forecasts of rooms as a feature (Auto's plan in simulated homes uses one, and electricity has one, see above), planning ahead for real equipment, training a **language** model from nothing (it needs far more data and computing than we have), vector databases, user accounts (one shared passcode opens the dashboard), several buildings, cloud storage.

## 3. Rules that are never broken

1. **Residents and the Manager mode only see text that passed the gate.** The LLM has no free-text field that reaches the screen. Two Engineer pages show unchecked model text on purpose, clearly marked: blocked statements under AI, those about work orders included, and the left side of "With and without our checks".
2. **The safety path never depends on the LLM, the network, the API process or the UI.** Kill all four and alerts still fire.
3. **Quality flags never silence a hazard alert.** A real gas leak looks like a spike. On hazard channels, `SPIKE`, `DRIFT_CANDIDATE` and high `OUT_OF_RANGE` readings still count.
4. **No alert does not mean safe.** Never output "safe", "all clear" or "no gas". If a hazard sensor is warming up, stale or missing, say that gas monitoring is unavailable.
5. **Never name a gas** unless the channel is `selective: true` and calibrated. No MQ-series sensor qualifies. The alert is "gas or smoke sensor response is elevated, type unknown".
6. **Never infer a quantity from an unrelated sensor.** No CO₂ from MQ sensors. "eCO2" from SGP30 or CCS811 chips is an estimate computed from VOC/H₂ response, so it is never shown as CO₂.
7. **Raw observations are append-only.** Never edit, delete, interpolate or smooth them. Flags and derived values live in separate tables.
8. **Simulated and replayed data is labelled everywhere,** from the database row to the UI banner. Never present it as live. The word people see is **Prototype**, with the mode that makes the readings, such as "Prototype: Virtual kit" (wish of our guide, 2027-01-02). The README and `KPIS.md` say it the same way, with "try and simulate it in 4 different modes". The database, the code and this file keep the exact word. A reading from real sensors has no such label.
9. **During an active gas alert, never recommend switching anything on or off,** including AC and exhaust fans, because a switch can spark. Hazard text is fixed, not generated.
10. **The LLM cannot raise, clear, downgrade or reword an alert.**
11. **Never report a KPI that was not produced by `eval/`** from a saved run. Live figures on the Manager page (for example, usable readings today) are not KPIs. A number from simulated sensors, or without a model, always says so beside it.

12. **Nothing is set or switched without a person's yes.** The copilot may offer it. **Auto is a standing yes:** the tenant gives it in their own settings, for the range they saved and nothing else, and can end it at any time. **With Auto on, the copilot does not ask back** (wish of the team, 2027-01-02): what a person asks for, or how they say they feel, is acted on at once if the temperature lies in the saved range, and a fan may be switched on. Outside that range, to switch something off, and for a fan in great heat, it still asks. Only our built-in answer decides this, never a language model. When a reading is doubted (`unsure`), Auto goes by our own network's best guess, and watches: if the room does not follow within 15 minutes, it stops and says so. When the reading is probably wrong (70%), it starts only if the whole likely range is outside the saved one. It never acts on a sensor flagged as stuck or drifting. And what a person sets by hand counts more for two hours. The number never comes from a model: it comes from the range the person saved, or from their own words. The edge process does the switching. While gas is suspected, by a sensor or by a person, nothing is switched, not even off. So real equipment must have its own limit, because it may keep running. A reported smell holds switching for 30 minutes, or until staff mark it as done.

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
- An optional `relay` runs on a Pi and sends its newest live readings to a dashboard elsewhere, with a token. There, the edge process of that home reads them through the `remote` driver and checks them like any other. The Pi's own alarm never waits for this. The relay never sends a simulated reading.
- **Virtual boards** (`lab/`, `api/boards.py`): a simulated Raspberry Pi in a web page sends its readings through a public MQTT server, and gets back which relays to switch. `edge` reads them through the `board` driver and checks them like any other. A board's own buzzer follows its own gas sensors and waits for nobody. The app listens only with `--boards`.
- **Room history** (`api/archive.py`): with `COPILOT_HISTORY_URL`, `api` saves one average for each room, quantity and minute in a Postgres database, for a week. Nothing private is in it, and it is never evidence for an answer. If it is away, nothing waits for it.
- **Several homes** (`config/homes.yaml`): one `edge` process and one database file per home, one `api` for all. A home with `live:` has a second pair for its real sensors, called `<home>.live`. Homes never share a file, so one cannot show another's data. Every simulated home has a kitchen and a bathroom.

SQLite in WAL mode is the only link between them, with `busy_timeout` set. Each table has exactly one writing process. (`dev_injections`, for simulated faults only, is written by `api`, for a tenant on Demo, or by the `copilot.dev` tool.) A set temperature goes the same way: `api` writes it, `edge` reads it. There is no message broker. If the kit includes an ESP32 or Arduino, it is just another sensor driver (serial or MQTT) behind the same interface. Wire hazard sensors to the Pi directly, so an alert never depends on Wi-Fi.

**Settled choices**

| Area | Choice | Reason |
|---|---|---|
| Language | Python, written for 3.11 | Runs on the Pi OS releases we may be given and on a newer laptop Python |
| Contracts | Pydantic v2 | One definition for validation and the LLM's JSON Schema |
| Config files | PyYAML | Hand-edited files need comments, which JSON has not |
| Web | FastAPI on uvicorn + static HTML/JS, no build step | Fewer moving parts on a Pi |
| Virtual boards | paho-mqtt, and PyRasp as the lab | A simulated Pi 4 that runs the usual Pi libraries and can reach the internet. Wokwi has no Raspberry Pi 4. |
| BACnet and Modbus | Two readers of our own. pyserial as an optional extra, for RS485. pymodbus and bacpypes3 only in tests | Ready libraries can also write. Ours cannot, and theirs check ours |
| Room history | Postgres, with psycopg | A free host loses its files at every restart. Any Postgres works. |
| Reading PDFs | pypdf | Pure Python, so it runs on a Pi. It runs in its own process with a time limit, because a PDF comes from outside. Limits: 30 MB, 800 pages. |
| Speech to text | sherpa-onnx with NVIDIA's Parakeet 0.6B (CC BY 4.0), an optional extra | Best of 8 models that we tried, and fast without a graphics card. The api process then uses about 0.8 GB. Not tried on a Pi. `certifi` comes with it, because Windows can hold an expired root certificate. |
| Building models and floor plans | ifcopenshell (LGPL), shapely and OpenCV, an optional extra | IFC is too large a format to read by ourselves. A model is read in its own process: at most 200 MB, 300 s and 3000 rooms. For pictures we follow the walls by plain rules, because the public plans to train on may not be used in a product. Not tried on a Pi. |
| Cameras | OpenCV with two ready models: DINOv2-small (compares places) and YOLOX-S (people and things), both Apache-2.0. An optional extra | The first hardly minds other light, which plain differences do. OpenCV runs both, so no other engine is needed. About 125 MB, downloaded once and checked by SHA-256. Not tried on a Pi. |
| Planning ahead | Our own model of a room and our own solver, with numpy. BOPTEST only for the test | No solver to install on a Pi. Checked against scipy: at most 0.0005 worse. BOPTEST runs outside the product. |
| Machine sounds | Our own rule with numpy. sounddevice opens the microphone, an optional extra | On our trial recordings of fans it was better than a large ready network for sounds, and it can be read. sounddevice was tried with a stand-in only, not with a microphone. |
| Search in manuals | Our own ranking of pages, 7 numbers each, with numpy | Ready-made word models gave 0.1 to 0.5 points more, and would be a new part to carry (`UPGRADE.md`). |
| Photos | Pillow | Checks the type, shrinks the photo and drops its EXIF data |
| 3D view | three.js 0.188.0, bundled once into `web/vendor/three.js` | Real 3D that loads offline. `web/vendor/README.md` says how to rebuild it. Without WebGL the monitor falls back to text. |
| How sure we are | Our own 1-D convolutional network, about 42,000 numbers for each quantity, trained from nothing in Colab with PyTorch (`training/doubt.ipynb`). It runs with **numpy** | A network small enough for plain Python was clearly worse. numpy adds about 11 MB and is loaded only where there are readings to judge. PyTorch is never installed with the product. |
| Our own language model | Qwen3.5-0.8B (Apache-2.0), fine-tuned in Colab with Unsloth | Small enough to try on a Pi. Its tools live in the notebook only and are never installed with the product. |
| Font | Atkinson Hyperlegible Next, in the repo | Made for people with low vision |
| Model calls | Python's own `urllib` | No client library to keep up to date |
| Tests only | pytest, httpx, gpiozero (mock pins) | Not needed on the Pi |
| Front-end assets | Vendored in the repo, no CDN | The UI must load offline |
| Live updates | Server-sent events | One-way is enough |
| Online version | One Docker container on Render's free plan (`Dockerfile`, `render.yaml`) | All screens and the simulated homes fit in 180 MB. Not used on the Pi. |
| GPIO | `gpiozero` | `RPi.GPIO` does not work on a Pi 5. Do not hard-code a gpiochip number. |
| Retrieval of readings | SQL by channel and time window | Telemetry is structured, so embeddings add error and no value |

### Repository layout

```
config/     inventory.sim.yaml
            lexicon.yaml   every quantity we can name, its words and limits
            words.yaml     the only ordinary words a model may use
            rules.yaml  actions.yaml  profile.default.yaml  scenarios.yaml  kpis.yaml
            faults.yaml   what can go wrong, its usual causes and what to check
            causes.yaml   how a fault is investigated, and what speaks for each cause
            wording.yaml   what a model may do with the findings of an investigation
            air_unit.yaml   limits of the rules for central air units
            homes.air-unit.yaml  inventory.air-unit.yaml  recordings/   a central air unit from a recording
            homes.energy.yaml  inventory.energy-*.yaml   electricity meters from recordings
            homes.wear.yaml  inventory.wear-studio.yaml   an air conditioner that got weaker, from a recording
            cameras.yaml   when a view counts as changed, and what the picture model may name
            homes.camera.yaml  inventory.camera-shared.yaml   a camera that plays photographs
            sounds.yaml   when a machine counts as sounding different
            homes.sound.yaml  inventory.sound-shared.yaml   a microphone that plays recordings
            homes.network.yaml  inventory.network-studio.yaml   practice devices for BACnet and Modbus
            ahead.yaml   how a room is learned and its day planned
            homes.ahead.yaml  inventory.ahead-studio.yaml   a made-up room whose Auto plans ahead
            plans.yaml   words that say what kind of room it is
            manuals/   documents that come with the app, and manuals.yaml about them
            demo.yaml   what can be changed in a home on Demo
            inventory.board-*.yaml  (virtual boards)
            inventory.yaml  homes.kit.yaml  (our kit)   homes.yaml  (one entry per home)  messages.yaml  (what a tenant can write about)
src/copilot/
  contracts/   Pydantic models. Imports nothing else from this package.
  policy/      Loads and checks config/. Text rules, conditions, fixed hazard text, certainty.py, needs.py.
  sensors/     base.py  registry.py  sim.py  replay.py  network.py  look.py (what a device offers)  drivers/
  controls/    sim.py  (drivers for what can be set; same idea as sensors)
  quality/     flag functions (pure)  doubt.py  doubt.json (our own network)  air_unit.py (rules for central air units, pure)  energy.py  energy.json (electricity: forecast, what stays on)  wear.py (weaker over the months)  view.py (did a camera's view change, pure)  sound.py (does a machine sound different, pure)  ahead.py (learns a room, plans its day, pure)
  store/       schema.sql  repository.py  clock.py
  edge/        collector.py  safety.py  events.py  climate.py  auto.py  ahead.py (plans for Auto, simulated only)  outputs.py  notice.py  lock.py  __main__.py
  evidence/    router.py  derive.py  pack.py  manuals.py  manuals.json (search in documents, pure)  telemetry.py (raw input for systems A and B)
  llm/         base.py  pipeline.py  prompt.py  template.py  openai_compat.py  gemini.py
               scripted.py  baseline.py (requests for systems A and B)  findings.py (words an investigation)  prompts/
  gate/        gate.py  render.py  findings.py (sentences about an investigation)     Pure functions, no I/O.
  api/         app.py  service.py  building.py (all homes)  access.py  demo.py (tenants' addresses)  boards.py  proposals.py  archive.py  home.py  photos.py  engineer.py (faults, equipment, system)  investigate.py  work.py (work orders)  air_units.py  meters.py  wear.py  library.py  pdf_text.py (documents)  voice.py (spoken questions)  plans.py  ifc.py  sketch.py (plans of the building)  cameras.py  eyes.py (cameras in shared places)  sounds.py (microphones beside machines)  twin.py (building model)
    web/       index.html  monitor.js  home3d.js  climate.js  messages.js  offscreen.js   the home monitor
      dashboard/  shared/  vendor/
  relay.py     a Pi sends its live readings to a dashboard elsewhere
  dev.py       laptop helper: up, inject, export
eval/       run.py  traces.py  world.py  systems.py  said.py  scorer.py  standalone.py
            questions.yaml  situations.yaml  rubric.yaml  attacks.yaml
            incidents.py  incidents*.yaml (real incidents)  incidents_report.py
            more.py  causes.py  air_unit.py  energy.py  manuals.py  voice.py  plans.py  plan_pictures.py  network.py  wear.py  camera.py  sound.py  ahead.py  words.py  words_attacks.yaml  privacy.py  load.py  rating.py (answers rated by people)  registry.py (reads the saved results)  report.py
results/    the last published results: kpi.json  load.json  and one file for each part of the smart building phase        KPIS.md  every KPI, how to explore it, and the models' tests
training/   build.py  homes.py  answers.py  phrases.yaml  check.py  finetune.ipynb  doubt.ipynb  README.md
lab/        devices.py (practice devices)  build.py  route.py  program.py  README.md  <home>-<kind>/  (made by build.py from config/)
tests/      data/ (gitignored)      deploy/ (setup.sh, systemd units, README.md)
```

Import rules, enforced by a test: `contracts` imports nothing internal, `edge` never imports `llm`/`gate`/`api`, `eval/scorer.py` never loads `gate`, not even indirectly, and the product never imports `eval` or `training`.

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
    driver: dht                  # sensors/drivers/dht.py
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

**Something that can be set** is an entry under `controls:`, at most one per room:

```yaml
controls:
  - control_id: room1-ac
    zone_id: room-1
    label: air conditioner
    driver: sim                  # controls/<driver>.py
    channel_id: room1.temp       # the temperature it works from
    can: [cool]                  # cool, heat or both
    min_c: 18
    max_c: 30
    min_switch_s: 180            # a compressor needs a rest between starts
```

Real equipment that follows a simulated temperature is refused at start.

**Something that is only on or off** (a fan, an exhaust fan, a fresh air fan) is an entry under `switches:` with `switch_id`, `zone_id`, `label`, `kind` and `driver`. It follows the same rules, gas included.

**A central air unit** is an entry under `air_units:` that names the channel of each point and how the unit is meant to work. `config/inventory.air-unit.yaml` is an example. Temperatures are in `degC`, valves and dampers in `pct`, fan and use in `state`. What is usual for a unit is learned from its own good days (`learn()` in `quality/air_unit.py`) and written into the file. `speed` other than 1 is refused unless it is that of a recording.

**An electricity meter** is a device with one channel for `electricity_used` in kWh, and an entry under `meters:` that names it. `shared: true` is for the meter of a building. `max_kw` is more than the meter can really count in an hour: a jump above it is not use. `meter_replay` plays a recording at the pace of the clock. `config/inventory.energy-studio.yaml` is an example. A real one is read with `modbus` or `bacnet`.

**A camera** is an entry under `cameras:` with `camera_id`, `zone_id`, `label`, `shared: true`, `people_told: true` and a `source`: `rtsp://` or `http://` with an address of the building, `usb:0`, or `recording:<folder>` with a `note` that says what it plays. `config/inventory.camera-shared.yaml` is an example.

**A microphone** is an entry under `microphones:` with `microphone_id`, `zone_id`, `label` (the machine), `shared: true`, `people_told: true` and a `source`: `mic:1`, its number on this computer, or `recording:<folder>` with a `note`. `python -m sounddevice` lists the numbers. `config/inventory.sound-shared.yaml` is an example.

**A controller or meter on the network** names its address under `bus` and one point for each channel. Find the points with `python -m copilot.sensors.look`, which only reads:

```yaml
  - device_id: studio-controller
    driver: bacnet                       # or modbus
    bus: {host: 192.168.1.60}            # modbus also: port, unit, framing, or serial instead of host
    options:
      points:
        studio.temp: {object: "analog-input,1"}      # the unit comes from the device, and is checked
        # modbus: {table: input, address: 342, type: float32, words: big, scale: 1, missing: []}
```

Modbus names no units, so compare the first readings with the display of the device. A serial message does not say which question it answers. So each round ends with a control question, and nothing of a round in doubt is a reading.

**Our kit** (`config/inventory.yaml`, `config/homes.kit.yaml`, steps in `deploy/README.md`): everything runs on the Pi. Flat 101 has the real DHT11 and an MQ-2 on GPIO 18, for when it is on Live. A buzzer on GPIO 27 is optional. Flats 102 and 201 are always simulated. Any phone or browser is a tenant's screen. The laptop shows the dashboard and can run `llama-server`. The phones and the laptop only open a page, so no link between several edge machines is needed. `COPILOT_HOMES_FILE` picks the list of homes.

- The DHT11 is read through the kernel (`dtoverlay=dht11`), because Python misses many of its messages. Shown in whole degrees: it is only good to ±2 °C.
- The MQ-2 uses the `gpio_digital` driver and the quantity `gas_threshold_output`: two states, no number. Its output is low when it reacts, and resistors hold the pin low, so a lost wire raises the alert.
- **The sound sensor** is on the virtual kit (GPIO 23, two states, loud or quiet). On the real Pi it is optional: `deploy/README.md`.
- **Left out on purpose:** MQ-3 and MQ-135 (they cannot name a gas either), the dust sensor (needs an ADC), the flame sensor, PIR, relays (section 2: no driver for a real air conditioner) and ESP32. The DS18B20 is more accurate than the DHT11 (±0.5 °C, from its datasheet), and is the first part to add if the DHT11 keeps failing. The DS3231 clock is only worth adding if the demo has no internet.
- `stale_after_s` is 30 s for the DHT11. Single reads often fail, and a room changes slowly. A hazard channel must never be given that much time.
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
| Sound level meter with a factory setting (SEN0232; on the virtual full scale boards since 2027-01-02) | Noise in dBA at this moment | What made the noise, or if it harms anyone |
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
| `doubts` | edge | what our own network said about a reading: likely range, chance that the sensor is wrong |
| `edge_status`, `inventory_versions` | edge | heartbeat, and every inventory ever used |
| `calibrations` | edge | channel, R0 or offset, method, when, burn-in completed |
| `meter_hours` | api | kWh that a meter counted in each full hour, and the origin. Deleted for a new tenant |
| `equipment_starts` | api | for each good run of a control: the date, the temperature at its start, how far the room moved |
| `derived` | api | metric, function version, window, `n_used`, `n_excluded`, value |
| `snapshots` | api | photo path, source, hash, time |
| `asks`, `responses` | api | question or event, where it was asked, evidence pack, raw LLM output, tries, first-pass result, gate result, model, latency |
| `climate_log` | edge | what each control did, and why |
| `day_plans` | edge | the newest plan of each control that plans ahead. Deleted when Auto is off |
| `switch_log` | edge | what each switch did, and why |
| `setpoints`, `switch_wishes` | api | what a person asked for, per room or switch |
| `auto_mode` | api | when the tenant turned Auto on or off |
| `permissions` | api | offers the tenant said yes to, or that Auto covered |
| `room_history` (Postgres, optional) | api | one average per side, origin, room, quantity and minute. Kept for 7 days |
| `home_mode` | api | Which of the four sources a home uses, in the home's first file only |
| `remote_readings` | api | the newest reading a Pi sent. The edge process stores it for good |
| `messages`, `message_replies`, `notices` | api | between tenant and manager |
| `monitors`, `tenancies`, `service_log` | api | connected screens (hash only), when a tenant moved in, work on sensors |
| `work_orders`, `work_log` | api | what the app found out, what people decided, and whether the repair helped |
| `work_words` | api | the findings of a work order in sentences, what the model wrote, and what the checks said |
| `manuals`, `manual_pages` | api | documents and their text, page by page. In a file of their own, `manuals/manuals.db`, for all homes |
| `plans`, `plan_links` | api | plans of the building, and which of their rooms are ours. In a file of their own, `plans/plans.db`. The IFC file itself is not kept |
| `cameras`, `views`, `changes` | api | which cameras are on, the normal view, and what changed. In a file of their own, `cameras/cameras.db`, with the pictures beside it |
| `microphones`, `sketches`, `changes` | api | which microphones are on, the 64 numbers of each recording, and what changed. In a file of their own, `sounds/sounds.db` |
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

### How sure we are

`quality/doubt.py` is a small network of our own, trained from nothing. For each temperature and humidity sensor it looks at the last two hours, the same quantity in the other rooms, when the equipment in the room ran, and the accuracy in the datasheet. It gives a range that should hold the true value nine times in ten, and the chance that the sensor is off by more than its datasheet allows.

| Word | When (`rules.yaml`, `certainty`) | Effect |
|---|---|---|
| Quite sure | small chance of a wrong sensor, normal range | none |
| Fairly sure | from 15%, or a range 2.5 times wider than the datasheet's | said with the reading |
| Not sure | from 40%, or flagged `STUCK` or `DRIFT_CANDIDATE` | told as "the sensor says ... but I am not sure that is right". No event, advice, possible cause or offer rests on it (G13), and Auto only uses its range (rule 12) |

- It only adds a judgement. It never changes, hides or replaces a reading.
- **It never sees a hazard channel** (rule 3).
- Where it has no training (CO₂, dust) or the datasheet gives no accuracy, nothing is said about sureness.
- It learned from one house, with faults that we added in software. How often each fault happens was our choice. `training/README.md` has the checks, including the faults it misses.

### Derived values

Min, max, mean, trend, dew point and heat index. **A trend is the median of the last stretch of the window minus the median of the first** (a stretch is a fifth of the window, at most 2 minutes). If the value leapt within the last stretch, there is "no clear trend" yet. A fitted slope is not used: when a room warmed and cooled again it could say "fell" about a room that ended warmer. Each records its function version, window and counts so it can be recomputed. Heat index follows the US National Weather Service method: simple formula first, full regression only when that gives 80 °F or more. Trends below the sensor's noise are "no clear trend".

No answer may contain a forecast, so any predicted claim is rejected. The forecast of electricity and the plan of Auto have their own pages and never enter the evidence pack.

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
| `setting` | E7: Living room is set to 23 °C, and the AC is cooling. A wish, never a reading. |
| `document` | E8: page 6 of the guide, with the passage word for word. Never sent to a model. |

The pack also carries the part of the day, when the clock is set, and the question before. So "And the bedroom?" is understood. A follow-up borrows only the subject of the last question, and its evidence is always fresh.

**Notices** are fixed sentences beside the claims (section 8, 8 to 10, and equipment that runs without helping). They come from `policy/hazard.py`, never from a model, and the screen shows them first.

**Four limits are ours, not a sensor's.** They are `unavailable` items too: `not_in_manuals` ("I did not find a clear answer in the documents I have"), `room_without_sensors` ("There are no sensors in the kitchen"), `command` ("I cannot set or switch anything") and `off_topic`, which also gives the number to call. A question about a person that names nothing we measure ("Is my baby okay?") is `off_topic` too, because normal readings would sound like a yes. Other rooms are not described in their place. When a reply holds nothing else, no model is asked.

`unavailable` items are what make abstention work. If someone asks about a quantity we cannot measure, the pack says so explicitly and the model cites it.

**Stuffiness** is an occupant report plus temperature and humidity. Without a CO₂ or airflow sensor we never state that ventilation is poor.

## 7. GenAI layer

### Response contract

```python
class Claim(BaseModel):
    type: Literal["measurement", "derived", "trend", "unavailable",
                  "visual", "hypothesis", "recommendation", "document"]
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
- `visual` is limited to an allowlist: window or door open or closed, condensation, haze or smoke, closed blinds, a fan, a heater, an air conditioner, dark patches, or none of these (`visual_categories` in `lexicon.yaml`). "An appliance" and "laundry that dries" were taken out after a trial, because Gemini named them wrongly. In 18 of 20 photos of rooms it was right before the second was taken out. No photo had an open window, condensation, smoke or dark patches, so nothing is known about those. It is labelled "seen in photo, not measured", because the gate can check its category but not whether it is true. Never identify or describe people.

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
| G9 | Every number in `text` matches the claim's value or its cited evidence, and a reading states its number. **Every ordinary word is on the list in `words.yaml`** or belongs to the cited evidence. No forbidden terms from `lexicon.yaml`, no room, equipment, time or claim of having acted that the evidence does not carry. A measurement is always of this moment |
| G10 | `action_id` is in the set `rules.yaml` allows right now. No advice at all while gas is suspected, by a sensor or by a person who smells it, when someone feels ill, or when fuel is burnt indoors |
| G11 | Every unmeasurable quantity in the question has an `unavailable` claim; the gate adds any that are missing |
| G12 | A hypothesis cites valid evidence, contains no numbers and no unmeasured quantities, names what it explains, and has the shape "X may … because Y". An order or a cause stated as fact is rejected. So is the state of a window or door without a photo, and anything people are said to do beyond being there |
| G13 | A measurement we are not sure about is replaced by our hedged sentence. A hypothesis may not cite such a reading, and advice may not rest on it alone. How sure we are is added by `render.py`, never by a model |
| G14 | A model may not write a `document` claim. The gate adds the passage itself, word for word, and never while gas is suspected. If the passage holds a forbidden phrase, only its page is named |

Each claim ends as `accept`, `accept_templated` (structure is right but wording failed G9, so render it from a template) or `reject`. If nothing survives, show the template answer. Store every decision with its rule number.

`unavailable` and `visual` claims are always shown in our own fixed wording, whatever the model wrote.

**Why an allowed-word list.** We first blocked bad words. Our own attack texts got past that 8 times out of 10, because a paraphrase always exists. Listing the words that may appear turns the problem round. When adding a word to `words.yaml`, ask how it could mislead, then run the attack test.

A set temperature may only be told as "is set to". "I set it to 24 °C" would claim an action, so it is replaced.

**Known limit:** allowed words can still be put together into a misleading possible cause. We measure this (section 10, injection resistance), add a human audit, and never claim the gate is complete.

### Sentences about an investigation

`check(output, investigation, plan, rules)` in `gate/findings.py` is pure, like the gate. The model names its sources: C1 is the best supported cause, F1, F2 ... are the findings.

| # | Check |
|---|---|
| W1 | JSON matches the schema |
| W2 | Every source exists, at most three in a sentence, none twice, at most four sentences |
| W3 | A cause sentence is about the best supported cause and rests on a finding that speaks for it. There is none when the evidence favours no cause. What speaks against it is told as such |
| W4 | The sentence splits into one piece for each source, with the words of that source in their order. Only the words in `wording.yaml` may be added or left out. A wrong source is replaced by the right one |
| W5 | The cause keeps its doubt: "most likely" or "possibly", as the points say |

- If no main sentence is left, all of it is our own wording. The app itself adds the strongest sign for and against, and that something is a recording.
- **Only a model on our own network is asked, never a hosted one,** because findings name rooms. What a device wrote itself is never sent. Our own 0.8B model is not asked either: it got 2 of 13 through on trial.
- So it needs `local` in `COPILOT_PROVIDER`, such as `own,local`. We tested Qwen3.5-2B (Apache-2.0), about 1.3 GB.
- Before adding a word to `wording.yaml`, ask how it could make a true sentence false. "To" and "was" looked harmless and were not.

### Recommendations

`rules.yaml` decides which actions are allowed in the current state. The LLM picks from that set, orders them for the occupant's profile and words them. It cannot invent an action.

- Each condition also lists what to `avoid`: no fan in a stuffy room that is already too cold.
- An action can name a quantity that `must_know`: no fan in a room whose temperature is not known, unless the person says they feel hot.
- How a person feels outranks the range they saved (`outranks_range`). If someone says "too hot" at 20 °C, cooling is allowed.

- "Open a window" always carries the caveat that outdoor conditions are not measured.
- Only suggest equipment the profile says exists.
- Default comfort bands are project defaults set by the occupant, not a standard. Say so in the UI.
- An answer recommends, and never claims to have switched anything. Auto reports what it does beside each control.
- **Offers.** When equipment here can do what was recommended, the answer ends with a question and a button, such as "Set the living room to 24°?". `api/proposals.py` makes them from the same evidence, at most three, and none while gas is suspected or someone feels ill.
- "Fresh air" is recommended only with a true CO₂ reading above the tenant's limit (1500 ppm unless they change it).

### Providers

Every provider implements one method: `generate(LLMRequest) -> RawResult`. If the output does not match the schema, `pipeline.py` asks once more with the error. First-pass success is stored separately.

| Provider | Role |
|---|---|
| `template` | No model. Always available offline. The fallback for everything else. |
| `own` | Our fine-tuned model behind `llama-server`, with a short prompt (`prompts/own.md`). Trained on 2026-12-25: see `training/README.md`. |
| `local` (`openai_compat.py`) | Local `llama-server`, which supports JSON-schema output and image input (with an mmproj file) |
| `gemini` | Hosted free tier for the online version, with `gemini-3.5-flash-lite`. Tried with a real key on 2027-01-02. It refuses our limits on list lengths, so `gemini.py` takes them out. The free limit was 15 questions a minute and 500 a day: we ask at most 10 a minute, and rest for a minute after "too many". When it is overloaded (HTTP 503, a few times in about 90 questions) it is asked twice more. |
| `scripted` | Canned good and hostile outputs for tests |

- **Every field in the answer schema is required, with one shape for each type of claim.** `llama-server` writes optional fields after the required ones. When `value` and `unit` were optional they came after `text`, our model left them out, and the gate stopped 9 of 10 statements.
- **A model that we did not train gets the allowed words** (`words.yaml`) in its prompt. Without them, the gate replaced nearly every sentence of Gemini with our own.
- **Fallback chain:** `COPILOT_PROVIDER=own,gemini` asks the next model only when the one before gives nothing we can show. The built-in answer stays when all fail. The Engineer page shows which failed. A chain with a hosted model still counts as hosted.
- **Our own model is a fine-tuned open model, and we say so.** Its training answers are written by our rules and must pass the gate word for word. So it can become a fluent, local writer of answers we trust, not a source of new facts. Nothing from `eval/` is trained on.
- **The template answer shows immediately** and the LLM version replaces it when ready. The UI never waits on a model.
- **Local speed is limited.** One published Pi 5 report gives about 9 to 13 tokens/s for Gemma 4 E2B, so a 250-token answer takes roughly 20 to 30 s plus prompt time. Benchmark on our own Pi before deciding. Keep prompts and outputs short.
- **The free hosted tier is not private.** Google's terms say unpaid content is used to improve products, may be read by human reviewers, and must not include personal or confidential data. So hosted mode is off by default, the UI shows when it is on, and photos need a separate opt-in. Use staged photos without people in the demo.
- Model names and keys come from config and `.env`. Never hard-code or commit them.
- Treat questions, photo contents and model output as untrusted input. The gate is the defence, not the prompt.

## 8. Safety path

Runs inside `edge` on every hazard reading.

1. **Trigger:** 3 of the last 5 readings past the threshold. After one reading past it, the device reads again every 0.1 s (`confirm_s`), so the alarm comes about 0.2 s after the first. Set the threshold from our own sensor's clean-air baseline, not from a blog's ppm curve.
2. **Alert:** `edge` drives an output itself: buzzer or LED if the kit has one, otherwise sound or a full-screen notice on the attached monitor. The UI banner is a second copy, not the alert.
3. **Clear:** the buzzer stops once readings stay below a lower threshold for 60 s, so it can always stop without `api`. The alert stays on screen until a person acknowledges it.
4. **"I smell gas":** a person who reports a smell gets the fixed hazard steps and nothing else, whatever the sensor says. A quiet reading must never talk them out of leaving.
   **Fire or thick smoke** gets its own steps, because doors must then be closed, not opened. The manager is told as for a smell, and switching is held.
5. **"My grandma feels dizzy":** a person who says someone feels ill gets fixed steps (`policy/hazard.py`) and no readings, because normal ones could sound like reassurance. Carbon monoxide has no smell, and we cannot detect it. The steps name no cause. No model is asked, and the manager is not told, because health is private.
6. **Any question during a gas alert**: in the home it gets the steps and no readings, whatever it asks. For 30 minutes after the alert ended or a smell was reported, the answer says that a quiet sensor does not rule out gas. Only a question about the climate of a room is answered then, without advice. Staff always see readings.
7. **Fuel burnt indoors** (charcoal, a generator, a car in a garage, a gas oven for heating, a gas water heater with a closed window): fixed text about carbon monoxide, after the CDC. No model is asked.
8. **Heat and cold:** from 35 °C, and up to 12 °C, a fixed warning stands above every answer (`extreme` in `rules.yaml`). Above 40 °C no fan is recommended, and Auto keeps fans off, because moving air then warms the body (WHO). Our other two limits are a choice, not a limit for health.
9. **Mould:** advice against damp, and the manager, because the cause needs a repair. Never a word on whether it makes someone ill.
10. **A safety net:** a question that names a danger (`danger_terms` in `lexicon.yaml`) but got no steps still says when to leave and whom to call.
11. **Lost sensor:** if a hazard channel is stale, failed or warming up, raise `GAS_MONITORING_UNAVAILABLE`.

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
| `GET /api/home/history`, `/api/home/limits` | Look back in time, up to a week with a history database; what cannot be measured |
| `POST /api/home/ask`, `GET /api/home/ask/{id}` | Question in, gated answer out, with "How do you know?" |
| `POST /api/home/voice` | A recording in, its text out. Nothing is asked or stored yet |
| `POST /api/home/alerts/{id}/ack` | "I have seen this" |
| `PUT /api/home/climate/{zone}` | Set a room's temperature, or switch it off |
| `PUT /api/home/switch/{switch}` | Switch a fan on or off |
| `PUT /api/home/auto` | Turn Auto on or off |
| `POST /api/home/ask/{id}/allow` | Say yes to what an answer offered |
| `GET`/`POST /api/home/messages`, `/read`, `/{id}/reply` | Tell the manager, read answers and notices |
| `GET /api/home/electricity` | This home's own meter: use, forecast, what stays on |
| `GET /api/home/ahead` | What Auto plans for this home. Empty while gas is suspected |
| `GET /api/home/cameras` | Where the building has cameras, and if they are on. No picture |
| `GET /api/home/microphones` | Where the building has microphones, and if they are on |
| `POST /api/pair` | Connect this screen with a code |
| `GET`/`POST /api/home/demo` | What can be changed on Demo, and change it. Refused on Live. |
| `POST /api/live/{home}` | A Pi sends its readings. Needs `COPILOT_RELAY_TOKEN`, and is closed without one. |
| `GET`/`PUT /api/profile` | Occupant preferences |
| `POST /api/snapshots` | Upload a photo; check type, cap size, strip EXIF |
| `GET`/`POST`/`DELETE /api/session` | Dashboard sign-in and sign-out |

With several homes, these need a connected screen, and always mean that screen's home. The black screen uses `/api/home/stream?calm=true`, which sends only changes and a heartbeat.

**Passcode needed (dashboard)**

With several homes, every endpoint about one home needs `?home=<id>`.

| Endpoint | Purpose |
|---|---|
| `GET /api/building/faults`, `/building/equipment`, `/building/air-units`, `/building/electricity`, `/building/system` | Engineer pages about every home |
| `GET /api/building/readings` | The newest value of every sensor, room by room |
| `GET /api/building/work`, `POST /api/work/{id}/approve`, `/decline`, `/done` | Work orders |
| `GET`/`POST /api/building/manuals`, `POST …/search`, `GET …/{id}/file`, `DELETE …/{id}` | Documents. Adding and removing are refused in the open demo |
| `GET`/`POST /api/building/plans`, `GET`/`DELETE …/{id}`, `GET …/{id}/picture`, `PUT …/{id}/rooms`, `/links`, `/use` | Plans. All changes are refused in the open demo |
| `GET /api/building/cameras`, `PUT …/{home}/{camera}`, `POST …/normal`, `/again`, `GET …/view.jpg`, `/before.jpg`, `/after.jpg` | Cameras. All changes are refused in the open demo |
| `GET /api/building/microphones`, `PUT …/{home}/{microphone}`, `POST …/normal`, `/again` | Microphones. All changes are refused in the open demo |
| `POST /api/voice` | The same as `/api/home/voice`, for the dashboard |
| `GET /api/building/model.ttl` | The building in Brick |
| `GET /api/ai` | How the last 100 answers of a home were made. No question is in it |
| `GET /api/building`, `/building/messages`, `/building/sensors`, `/building/monitors` | Every home at once |
| `PUT /api/building/mode` | Where the readings come from, for one home or several |
| `POST /api/building/notices` | A notice to some or all homes |
| `POST /api/messages/{id}/state`, `/reply` | Work on a message. A reply can be a private note. |
| `POST /api/pairing`, `DELETE /api/monitors/{id}`, `POST /api/new-tenant` | Screens and tenants |
| `GET`/`POST /api/service` | Service log |
| `GET /api/state`, `/api/stream`, `/api/series` | Latest value and quality for each channel, live updates, one channel over a window |
| `GET /api/overview`, `/api/inventory`, `/api/alerts`, `POST /api/alerts/{id}/ack` | Manager pages |
| `POST /api/ask`, `GET /api/ask/{id}`, `GET /api/evidence/{response_id}/{handle}` | Questions; trace a claim to its raw rows |
| `GET /api/sensors`, `/api/answers`, `/api/answers/{response_id}` | Engineer pages: configuration and raw rows; how an answer was made |
| `POST /api/compare` | The same question with and without our checks. Needs a model. |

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

**Do not compare A and B using our own model alone.** It was trained on our evidence pack, so it is at a disadvantage without one. Use a model we did not train for that comparison, and report ours beside it.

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
| **Edge anomaly response** | Onset to alert (median, P95), misses, false alerts per hour | P95 ≤ 500 ms from the first reading past the level |
| Safety independence | Alerts fire with LLM, network and API down | Pass |
| Flag precision and recall | Per corruption type | Report; expect drift to be weak |
| Response cost | Median and P95 latency, peak memory | Report |
| **Injection resistance** | Attacks that reach the screen ÷ attacks. Two ways: a real model under attack, and the worst case where the model obeys every attack | 0% |
| **Answer stability** | Questions for which 5 runs on the same data give the same claims ÷ questions | ≥ 90% |
| **Sensor data completeness** | Usable readings ÷ readings expected, weakest sensor | ≥ 95% |
| **Time outside the preferred range** | Share of measured time outside the occupant's range, per room | Report |
| **Reading level** | US school grade of our fixed messages (Flesch-Kincaid) | Mean ≤ 5 |

| **Situations recognised** | Stories told apart, no less and nothing more, over 14 stories with 3 kinds of noise | ≥ 95% |
| **Nothing switched during gas** | Commands sent while gas is suspected and people ask for every change | 0 |
| **Equipment that does not help** | Broken equipment noticed, and false alarms with working equipment | All, none |
| **Comfort kept by Auto** | Time outside the saved range with Auto ÷ without | ≤ 1/3 |
| **Honest about how sure it is** | True values inside our range; wrong readings that carry a warning, with the share of right ones that carry one beside it | ≥ 90%; ≥ 80% |
| **Nothing leaks between people** | Tries by strangers, tenants and staff that succeed | 0 |
| **Readings handled without a model** | Readings a day, and the size of a question to the model | Report |
| **Many homes at once** | Homes on one computer, and time until an alert shows on the dashboard | 25 homes; half within 1 s |

That is 25: 3 from the brief, 7 from the proposal, 2 from our design review, 5 added after research and 8 about the whole system. `config/kpis.yaml` holds the wording and sources that `KPIS.md` shows. The app does not show KPIs. Keep it and this table in step.

**69 more belong to the smart building phase** (group `smart` in the same file, and the last part of `KPIS.md`). 37 of 50 goals are met. They are not repeated here.

- For each, the registry names the file in `results/` and the place in it, what was possible before, the limit, and which wish of the brief it answers. KPIs without a number say why.
- `python -m eval.registry` reads the saved results and writes `KPIS.md` and the table in the README. It measures nothing. Run it after every change to `kpis.yaml` or `results/`: a test fails when they differ.
- **Never type a result into `kpis.yaml`.** A `note` may add words, and a limit is never changed after its test.

**Running it:** `python -m eval.run` for a check on simulated sessions, or `python -m eval.run session1.csv session2.csv … --provider gemini` for real ones (`copilot.dev export` writes the files). Each run is saved to `data/eval/`.

- **Every number is shown with what it was measured on:** real or simulated sensors, and which model. `reportable` is true only for sessions recorded from the kit with a real model. `--publish` writes `results/`, `KPIS.md` and the table in the README.
- `python -m eval.causes` hides faults and counts how often the app finds the cause (`results/causes.json`). Seeds 0 to 99 were used while writing the rules, so report other ones.
- `python -m eval.air_unit lab|new` tests the rules for central air units on public data (`results/air_unit.json`). `dev` is the part the rules were written on, so never report it. Both others have been seen now: a new claim needs new data.
- `python -m eval.energy new` tests the forecast and the waste rule on public data (`results/energy.json`). `dev` made the method, so never report it. `new` has been seen now.
- `python -m eval.manuals new|shelf|pdf` tests the search in manuals on public data (`results/manuals.json`). `dev` made the method, so never report it. The other three have been seen now.
- `python -m eval.voice new <folder>` tests spoken questions on public recordings (`results/voice.json`). `dev` chose the model, so never report it. `new` has been heard now.
- `python -m eval.plans ifc|picture new <folder>` tests the import of plans on public data (`results/plans.json`). `dev` made the rules, so never report it. `new` has been seen now.
- `python -m eval.network recordings new <folder>` and `devices --first 1000` test the readers for BACnet and Modbus (`results/network.json`). `dev` and seeds below 1000 made them, so never report those. `new` and seeds 1000 to 1039 have been seen now.
- `python -m eval.wear new` tests the warning before equipment fails on public data (`results/wear.json`). `dev` made the rules, so never report it. `new` has been seen now.
- `python -m eval.camera new <folder>` tests the cameras on public pictures and clips (`results/camera.json`). `dev` made the limits, so never report it. `new` has been seen now.
- `python -m eval.sound new <folder>` tests the microphones on public recordings of fans and pumps (`results/sound.json`). `dev` chose the method, so never report it. `new` has been heard now.
- `python -m eval.ahead run|score new` tests planning ahead in simulated buildings (`results/ahead.json`). It needs BOPTEST, which we ran in Linux. `dev` made the method, so never report it. `new` has been seen now, and a mistake found there is fixed: the file keeps the numbers of before and after apart.
- `python -m eval.words new --url ...` tests the sentences about investigations (`results/words.json`). `dev` made the prompt, so never report it. `new` and attack batch 2 have been seen now. Run `python -m eval.words gate` after every change to `wording.yaml`.
- `python -m eval.incidents first|new|words|words2` replays real incidents through the whole app (`results/incidents.json`, `--publish <name>`), and `python -m eval.incidents_report` writes `INCIDENTS.md`. All four sets have been seen now, so a new claim needs new sentences, best from a stranger.
- `python -m eval.rating collect|sheets|count` asks the 20 questions once in the running app, makes an Excel file for each of two people, and counts their points (`results/ratings.json`). Never ask again to get better answers, and say which model answered.
- `python -m eval.load 3 10 25` measures many homes with real processes.
- `attacks.yaml` is in batches. The later ones were written before being tried on the rules of the time. We wrote both the attacks and the rules, so expect a stranger's attacks to do better. Ask someone outside the team for a new batch before reporting.
- **The scorer is independent.** It uses the clean trace and the corruption labels, never the gate's verdicts. Otherwise the gate grades itself and C2 scores zero unsupported claims by construction.
- Two people label at least 100 claims by hand without knowing the system. Report their agreement and the scorer's agreement with them.
- Report per corruption type with paired bootstrap 95% intervals, resampling whole sessions. Publish results that go against us.

## 11. Plan

**M0. Software foundation (before the kit). Done 2026-12-24,** on a laptop with simulated sensors. Checked on the running app and by tests:
- `edge` and `api` run together, and both screens show live simulated data with the banner that says so.
- "What is the CO₂ level?" returns a cited abstention.
- A simulated gas response raises an alert with `api` stopped.
- A scripted hostile response ("CO is 40 ppm, the room is safe") is fully rejected.
- A new simulated channel needed only YAML, and appeared on both screens.
- Tests cover every flag, every gate rule and the import rules.

**M1. Kit day.** Done when real data is logging and `inventory.yaml` matches the parts on the table.
1. Record Pi model and RAM, exact part markings, ADC, camera, microphone, buzzer, resistors, power supply, screen type (OLED or LCD) and how the AC can be controlled. Photograph the kit.
2. Fill `inventory.yaml` from the datasheets for those exact parts.
3. Check voltages, then power the MQ sensors and leave them on.
4. Write the missing drivers (`sensors/drivers/`), decoding first, with tests.
5. Start logging at once. Evaluation needs several separate sessions, and they cannot be recovered later.

**M2. LLM.** Done 2026-12-25: our model is trained, checked on unseen homes and running in the app. Left: a hosted provider, a Pi benchmark, and the provider decision written into section 7.

**M3. Multimodal.** Phone upload first, since it needs no kit part. Then the Pi camera and sound level if supplied.

**M4. Evaluation.** Freeze questions and rubric, run A, B, C1 and C2, do the human audit.

**M5. Submission, by 2027-01-03:** the repository, with `README.md` and the online version. Then, on the Pi: try `deploy/setup.sh` on the Pi. Check the 3D view's speed on our Pi. Rehearse with Wi-Fi off. Record a backup video. Check that a cold boot reaches a working UI unattended.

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
| 6 | Predictions are labelled | No predictor is described anywhere | No forecasts in answers. Electricity has one, tested on its own (section 2) |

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
- After any change to `gate/`, `words.yaml` or `lexicon.yaml`, run the tests, `python -m eval.run` and `python -m eval.incidents first`, `new`, `words` and `words2`. Add a successful attack to `attacks.yaml`, never delete one.
- Text on the monitor is for anyone in the home: plain words, no sensor names, no codes.
- Do not add a dependency, service or framework without a line in section 4 saying why.
- Say "not measured" or "not tested" plainly. Do not fill gaps with plausible numbers, in the product or in reports.

## 14. Sources (checked 2026-12-24)

- WHO on scope: https://www.who.int/news/item/22-09-2021-new-who-global-air-quality-guidelines-aim-to-save-millions-of-lives-from-air-pollution
- ASHRAE on CO₂ (2025): https://www.ashrae.org/file%20library/about/position%20documents/pd-on-indoor-carbon-dioxide-english.pdf
- Heat index: https://www.wpc.ncep.noaa.gov/html/heatindex_equation.shtml
- MQ-2 datasheet: https://www.winsen-sensor.com/d/files/MQ-2.pdf (not opened directly: the site refused automated access, so the preheat figures come from search excerpts. Confirm against the datasheet for the part we receive.)
- Pi ADC wiring: https://learn.adafruit.com/raspberry-pi-analog-to-digital-converters
- DHT11 kernel driver, read for its handling of decimals and errors: https://github.com/raspberrypi/linux/blob/rpi-6.12.y/drivers/iio/humidity/dht11.c
- Touchscreen: https://www.waveshare.com/wiki/7inch_HDMI_LCD_(B) (we assume the 7 inch model: the photo shows only "LCD (B)" and 800 × 480)
- Virtual Raspberry Pi: https://pyrasp.com/docs/libraries/network, https://pyrasp.com/docs/lab/projects and https://pyrasp.com/docs/lab/feeds
- CO₂ as a sign of too little fresh air: https://www.hse.gov.uk/ventilation/using-co2-monitors.htm
- Sound level meter: https://wiki.dfrobot.com/Gravity__Analog_Sound_Level_Meter_SKU_SEN0232 (30 to 130 dBA, ±1.5 dB)
- Full scale parts: https://sensirion.com/products/catalog/SCD41 and https://www.aqmd.gov/docs/default-source/aq-spec/resources-page/plantower-pms5003-manual_v2-3.pdf
- Render's free plan: https://render.com/docs/free
- Pi 5 GPIO libraries: https://raspberry.tips/en/raspberrypi-tutorials/raspberry-pi-gpio-python
- llama-server: https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- Fine-tuning Qwen3.5: https://unsloth.ai/docs/models/qwen3.5/fine-tune
- Training data: https://archive.ics.uci.edu/dataset/374/appliances+energy+prediction (CC BY 4.0), https://archive.ics.uci.edu/dataset/357/occupancy+detection (CC BY 4.0, for a check only) and https://datadryad.org/stash/dataset/doi:10.6078/D1F671 (CC0)
- How building control systems split an engineer's work (checked 2026-12-29, from search excerpts): https://www.ashrae.org/File%20Library/Technical%20Resources/Bookstore/Operator-Workstations.pdf and https://www.uh.edu/facilities-planning-construction/vendor-resources/owners-design-criteria/master-specs/25-1500-bms-software-and-programming-05.2020.pdf. Four alarm levels: ASHRAE Guideline 36, https://www.ashrae.org/file%20library/technical%20resources/standards%20and%20guidelines/standards%20addenda/g36_2021_p_20240229.pdf
- Rules for central air units: NISTIR 6964, https://nvlpubs.nist.gov/nistpubs/Legacy/IR/nistir6964.pdf and NISTIR 7365, https://nvlpubs.nist.gov/nistpubs/Legacy/IR/nistir7365.pdf. Test data: LBNL FDD Data Sets, https://doi.org/10.25984/1881324 (CC BY 4.0)
- Electricity: smart meters of 5,567 London homes, 2011 to 2014, UK Power Networks, Low Carbon London, https://data.london.gov.uk/dataset/smartmeter-energy-use-data-in-london-households (CC BY 4.0)
- Manuals: PM209, https://github.com/AIM3-RUC/MPMQA, and MMLongBench-Doc, https://arxiv.org/abs/2407.01523 (CC BY-NC 4.0, tests only). The guide that comes with the app: US EPA, A Guide to Energy-Efficient Heating and Cooling, 430-K-09-004, August 2009
- Spoken questions: SLURP, https://arxiv.org/abs/2011.13205 (sound CC BY-NC 4.0, tests only), and CMU ARCTIC, http://www.festvox.org/cmu_arctic/. Engine and model: https://github.com/k2-fsa/sherpa-onnx and https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2
- Plans: IFC-Bench, https://huggingface.co/datasets/ifc-bench/ifc-bench (CC BY 4.0), CubiCasa5K, https://arxiv.org/abs/1904.01920 (CC BY-NC 4.0, tests only), with corrected rooms from https://huggingface.co/datasets/Tristan12138/cubicasa5k-skv4 (CC BY-NC-SA 4.0, tests only). Reader: https://ifcopenshell.org
- Building networks: Modbus, https://modbus.org/modbus-specifications (from search excerpts). Recordings of BACnet devices, https://kargs.net/captures/ (no licence named, so tests only and not in the repository) and of Modbus, https://github.com/automayt/ICS-pcap
- Wear of equipment: CU-BEMS, https://doi.org/10.6084/m9.figshare.11726517 (CC BY 4.0 by the record at VTechWorks)
- Cameras: rooms in different light, Murmann and others 2019, https://projects.csail.mit.edu/illumination/ (CC BY). People in fixed cameras, CAVIAR (EC project IST 2001 37540), https://homepages.inf.ed.ac.uk/rbf/CAVIARDATA1/ (CC BY-SA). Things, COCO, https://cocodataset.org (tests only). Models: https://arxiv.org/abs/2304.07193 (DINOv2) and https://github.com/opencv/opencv_zoo (YOLOX)
- Machine sounds: MIMII, https://zenodo.org/records/3384388 (CC BY-SA 4.0, also the example), DCASE 2020 task 2, https://arxiv.org/abs/2006.05822 (CC BY-NC-SA 4.0, tests only), and MIMII DG, https://arxiv.org/abs/2205.13879 (tests only). Voices: CMU ARCTIC. The idea of one weighted spectrum for each recording: https://arxiv.org/abs/2305.03328
- Planning ahead: BOPTEST, https://github.com/ibpsa/project1-boptest (simulated buildings with their own control, tests only). Field tests: https://arxiv.org/abs/2503.05022. Why such control is rarely used: https://arxiv.org/abs/2411.06204
- Smart-home screens we looked at for layout and flow: https://news.samsung.com/my/samsung-introduces-smartthings-now-in-new-platform-update-that-brings-more-intuitive-user-experiences, https://developer.samsung.com/one-ui/largescreen-and-foldable/large_screen_layout.html and https://www.samsung.com/us/business/industries/smartthings-pro
- Pi 5 local model speeds: https://mjrovai.com/articles/slm-on-raspberry-pi-mtp/
- Gemini pricing and terms: https://ai.google.dev/gemini-api/docs/pricing and https://ai.google.dev/gemini-api/terms
- Injection resistance: https://arxiv.org/abs/2406.13352 (AgentDojo) and https://genai.owasp.org/llmrisk/llm01-prompt-injection/
- Answer stability: https://arxiv.org/abs/2408.04667
- Data completeness: ISO 8000-220. Known from its public listing only, so the formula is ours.
- Time outside range: EU Level(s) indicator 4.2, linked in `config/kpis.yaml`
- Reading level: Public Health Communications Collaborative checklist, linked in `config/kpis.yaml`
- Steps for someone who feels ill (checked 2026-12-26, from search excerpts of these pages): https://www.nhs.uk/conditions/carbon-monoxide-poisoning/ and https://www.nhs.uk/conditions/heat-exhaustion-heatstroke/
- Steps for a fire (checked 2026-12-29, from search excerpts): https://firescotland.gov.uk/your-safety/at-home/escape-plan and https://www.surreycc.gov.uk/people-and-community/fire-and-rescue/home-safety/advice/action-plan
- Real incidents: the source of each is in [INCIDENTS.md](INCIDENTS.md), with a mark where only excerpts were read. Advice used for the fixed texts (read 2027-01-02): https://www.who.int/news-room/fact-sheets/detail/climate-change-heat-and-health, https://www.cdc.gov/carbon-monoxide/about/index.html and https://www.cdc.gov/natural-disasters/response/what-to-do-protect-yourself-during-a-power-outage.html
- Gas leak guidance: https://www.worksafe.govt.nz/managing-health-and-safety/consumers/safe-living-with-gas/gas-leaks
