# Upgrade: from climate copilot to smart building copilot

The state of this upgrade, task by task. [DESIGN.md](DESIGN.md) stays the source of truth for the rules, and its section 3 holds for everything here. Work happens on the branch `feat/smart-building`. The hackathon submission is `feat/m0-foundation` and does not change.

**Read this first**
- Nothing below was measured with real sensors or a real building.
- "Partly" and "Missing" mean that. An idea, a page or a target is never counted as done.

## 1. Tasks

| # | Task | Outcomes | State |
|---|---|---|---|
| 1 | Audit, research, plan (this file) | all | Done 2026-12-30 |
| 2 | Investigate faults, work orders, memory of repairs, building model in Brick | 3, 7, 9, 10, 11, 12 | **Done 2026-12-30** |
| 3 | Fault detection for central air handling units, tested on the public LBNL data | 3 | Next |
| 4 | Energy: meter readings as a quantity, forecast against simple baselines, waste found | 5 | Open |
| 5 | Documents: manuals searched with page numbers as evidence for answers and work orders | 1, 10, 11 | Open |
| 6 | Voice questions, understood on our own machine | 1, 6 | Open |
| 7 | Floor plan and IFC import into the building model | 1, 9 | Open |
| 8 | BACnet and Modbus sensors, reading only | 2 | Open |
| 9 | Condition of equipment over time: a warning before it fails | 4 | Open. Remaining life stays out until we have failure data |
| 10 | Live camera: changes in a view, then the picture model. No recognising of people | 1, 8 | Open. Needs a camera and people's consent |
| 11 | Machine sounds: does this fan sound different? | 1, 4 | Open. Needs a microphone |
| 12 | A language model that words the findings of an investigation, through the gate | 7, 11 | Open |
| 13 | Control that plans ahead (MPC), in a simulator only | 5, 7 | Open |
| 14 | All KPIs of section 6 in `config/kpis.yaml` and `KPIS.md` | 12 | Open |

## 2. Audit: what the system could do before, and now

Checked in the code on 2026-12-30: about 16,000 lines without bundled libraries, 20 test files.

| # | Outcome | State | What is there | What is missing |
|---|---|---|---|---|
| 1 | Multimodal understanding | Partly | Text questions, sensor readings, photos (four things only, never people) | Voice, sound, live video, floor plans, BIM/IFC, documents |
| 2 | Building intelligence | Partly | Live state of every room, sensor and unit, how sure each reading is | Occupancy, whole-building systems, links to a building management system |
| 3 | Fault detection | Partly | 16 kinds of fault. **New:** 11 of them are investigated and their causes ranked | Electrical and plumbing faults (no such sensors), central HVAC (task 3) |
| 4 | Predictive maintenance | Missing | **New:** work orders with a level and a date | Predictions and remaining life |
| 5 | Energy optimisation | Missing | Auto stops equipment in the middle of the saved range. Run times are counted | A meter, a forecast, savings |
| 6 | Occupant intelligence | Mostly | Comfort questions, saved range, messages, air quality where a sensor exists | Voice, patterns over weeks |
| 7 | Agentic operations | Partly | Offers that need a yes, Auto. **New:** investigates alone with four specialists, plans the first step, asks for approval, checks the result | Actions other than temperature and switches |
| 8 | Safety and security | Partly | Gas and smoke alert without a model, fire and illness steps, the same trouble in several homes | Security events, cameras. Not a certified alarm |
| 9 | Digital twin | Partly | 3D rooms from the inventory. **New:** export of homes, rooms, sensors and equipment in Brick | Import of real plans |
| 10 | Building memory | Partly | A week of room history, service log. **New:** every repair with its cause and whether it helped | Manuals, history over years |
| 11 | Explainability | Mostly | Every statement has its evidence, 13 rules check a model's text. **New:** each finding names its readings | People rating the explanations |
| 12 | Continuous improvement | Partly | **New:** repairs that worked count for the next fault, and failed ones against it. The Work page says how often the first cause was right | Learning in the network and the language model |

## 3. What the research says

How far we checked each source: **A** we read the abstract at the source on 2026-12-30. **S** we saw only search excerpts, so open it before quoting it. Nothing here was read in full.

| Source | Date | What it did and found | Limits | Can we use it? |
|---|---|---|---|---|
| [LLMs for HVAC operations, review](https://arxiv.org/abs/2609.05314) **A** | Sep 2026 | Coded 66 studies. **None was ready for industry now**, 3 were close, and none ran in daily use. Best near uses: point names, answers from documents, advice around physics-based control | Studies to March 2026 | Sets our direction: a model advises and words things. Rules and people decide |
| [LLM frameworks for fault diagnosis](https://arxiv.org/abs/2509.23113) **A** | Sep 2025 | Models did best with summarised statistics instead of raw data. Several specialised prompts were more sensitive than one | Simulated. Models judged their own sureness badly | Specialists get worked-out findings, not raw rows |
| [Defeating prompt injections by design (CaMeL)](https://arxiv.org/abs/2503.18813) **A** | 2025 | The plan comes only from the trusted request, so untrusted data cannot change it. 77% of tasks with provable security, 84% without a defence. Code released | Some loss of usefulness | Our investigation plan is a file. Nothing a sensor, tenant or document says can add a step |
| [AssetOpsBench](https://arxiv.org/abs/2506.03828) **A** | 2025, updated 2026 | 140+ questions and 4 specialised agents for industrial maintenance | Industrial assets, simulated data source | A way to test task 12 |
| [Lessons from field tests of MPC and RL](https://arxiv.org/abs/2503.05022) **A** | 2025 | 104 papers. **71% used protocols that may mislead.** The rest saved 16% of cost in homes and 13% in commercial buildings | Few long tests | Target for energy, and a warning against larger claims |
| [Why has advanced HVAC control not achieved its promise?](https://arxiv.org/abs/2411.06204) **A** | Nov 2024 | Works in research, but is hardly adopted. Calls for a clear business case | An argument, not an experiment | Task 13 stays in a simulator |
| [PILLM](https://arxiv.org/abs/2510.17146) **A** | Oct 2025 | A model writes detection rules, and physics limits them. Reports the best results on a public building fault data set | The abstract gives no number | Idea for task 3: rules people can read |
| [LBNL fault data](https://www.osti.gov/biblio/1881324) **A** | 2022 | Labelled faults for 7 HVAC systems, simulated, from laboratories and from real buildings, with Brick files. CC BY 4.0 on [OpenEI](https://data.openei.org/submissions/5763) | Mostly commercial equipment | Task 3. An [earlier part](https://figshare.com/articles/dataset/11752740) is about 40 MB, but its page names no licence |
| [BuildingsBench](https://arxiv.org/abs/2307.00142) **A** | 2023 | Load forecasts for over 1,900 real buildings. Models trained on simulated buildings worked well on real commercial ones | Homes are much harder: the repository lists 13.3% error for commercial buildings and 79.3% for homes (**S**) | Task 4, and a fair target |
| [Building Data Genome 2](https://arxiv.org/abs/2006.02273) **S** | 2020 | Hourly data of 3,053 meters in 1,636 buildings | No homes. Licence to be read | Task 4 |
| [FDD tools in practice](https://www.energy.gov/node/4317732) **S** | 2020 | Median saving of 9% with fault detection tools, 2 years to pay back | Whole buildings, so other causes count too | The strongest case for tasks 2 and 3 |
| [BuildingQA](https://eta.lbl.gov/publications/buildingqa-benchmark-natural) **S** | 2025 | 188 questions on Brick graphs of 4 buildings. Best score without training: F1 0.38 | Four buildings | Do not let a model query the graph freely |
| [BIM questions by exploration](https://arxiv.org/abs/2605.01698) **S** | 2026 | 1,027 questions on 37 IFC models. The quality of the model file mattered more than the language model | Needs a large model | Task 7: check the file first |
| [SINERGYM](https://arxiv.org/abs/2412.08293) **A** | Dec 2024 | Open simulator for building control, on EnergyPlus | Simulation | Task 13 |
| [DCASE 2025, machine sounds](https://arxiv.org/abs/2506.10097) **A** | 2025 | 119 entries for finding odd sounds of unknown machines. Several approaches can compete, small models too | Clean recordings help a lot | Task 11 |
| [EventVAD](https://arxiv.org/abs/2504.13092) **A** | 2025 | Finds unusual events in video without training. 82.0% AUC on UCF-Crime (**S**) | Research. Heavy for our hardware. A score like this gives many false alarms | Task 10 starts smaller |
| [Quantised Whisper](https://arxiv.org/abs/2503.09905) **S** | 2025 | Speech to text on small devices. Others report about 4 to 5% wrong words for `base.en` | Clean English speech. Indian accents not checked | Task 6 |
| [Remaining life of building assets](https://papers.phmsociety.org/index.php/phme/article/download/4993/2831) **S** | 2025 | Fan coils with little failure history: running data alone did not show the wear | One pilot building | Why we do not promise remaining life |
| [Brick 1.4.4](https://github.com/BrickSchema/Brick) (file read) | 2025 | The open vocabulary for sensors, equipment and places | No class for a dehumidifier or a fresh air fan. 1.5.0 is out since October 2026, and we have not checked it | Used in task 2 |
| [Security of building protocols](https://par.nsf.gov/servlets/purl/10639844) **S** | not checked | Survey of 7 protocols. Plain BACnet/IP and Modbus accept commands from anyone who reaches them | | Task 8 only reads |

**Research prototypes:** everything about language models that run HVAC, IFC questions and video. **In real use for years:** rule-based fault detection, BACnet, Brick and speech to text.

## 4. Gaps, and what we chose

| Gap | Options | Choice and why |
|---|---|---|
| The app listed the same causes every time | A language model reasons freely, a trained classifier, rules with weights | **Rules with weights.** No labelled faults of homes exist to train on, and no reviewed study of a model was ready for use. Every step can be read |
| Nobody was asked, and nothing followed | A maintenance product, our own list | **Our own list,** in the home's database, with one state for each step and a log that is never changed |
| No learning from repairs | Retrain, count | **Count,** and only repairs that a person explained and the app then saw work. A few cases cannot train anything |
| The building was only a list | A graph database, the inventory as a graph | **The inventory as a graph.** It cannot differ from what the edge process runs on. Brick is the exit |

## 5. How the new part works

```
edge process ─► readings, flags ─► faults (engineer.py) ─► caretaker, every 20 s (work.py)
                                                              │ lasted for two looks?
     plan for this kind of fault (config/causes.yaml) ◄───────┘
              │
   sensor ─ equipment ─ building ─ memory      specialists: they only read, each finding names its readings
              └───────► causes ranked ─► work order: proposed
                                              │ a person approves (never while gas is suspected)
                                              │ a person does it, and says what it was
                                              ▼
                        the app looks again after 5 minutes: fixed, or still there ─► memory
```

- **No language model takes part.** So it works offline, and a text cannot steer it.
- **What it may do alone:** read, and write its own list. It never switches, sets or repairs anything.
- **When it does not know,** it says that the evidence does not favour one cause.
- **Points are not a probability.** They are weights that we chose.
- **Simulated homes never teach real ones.** Their repairs count only for other simulated homes.
- **"Repaired" needs proof.** Equipment that was switched off shows no fault, so it must have run again first.
- **It is not in the safety path.** The gas alarm works without it.

## 6. KPIs of this phase

A target is a goal. **"Not measured" means that we have no number.** KPIs that existed before are in [KPIS.md](KPIS.md), and are not repeated with new numbers here.

| KPI | How it is measured | Before | Target | Result |
|---|---|---|---|---|
| **First cause is right** | 10 hidden causes, 20 runs each with random strength and distractions, through the real edge process. Runs 100 to 119, never looked at while writing the rules. `python -m eval.causes --seeds 20 --first 100` | 40.0%: the old list always began with the same cause | 80% | **97.5%** (195 of 200), simulated sensors |
| Right when it says "most likely" | The same runs | No such statement | 95% | **97.8%** (175 of 179), simulated sensors |
| Fault noticed at all | The same runs | Not measured | 95% | **99.5%**, simulated sensors |
| Work orders in a home where nothing is wrong | 20 simulated hours | No work orders | At most 1 in 24 hours | **2 in 20 hours. Not met** |
| Right when the first cause was right in real homes | Finished work orders where the repair worked, on the page Work | No record | 80%, from 30 repairs on | Not measured |
| Physical actions that nobody allowed | Every command sent, compared with what a person or their Auto setting allowed | 0 of our gas test cases (KPIS.md) | **0, always** | The new part has no way to send a command (test) |
| Fault detection: precision, recall, F1 | Labelled LBNL data, whole faults held back | No such ability | F1 0.80 on data never seen | Not measured (task 3) |
| Energy forecast | Error for the next 24 hours, against "the same as last week" | No such ability | 20% better than last week's values | Not measured (task 4) |
| Energy saved | Same weeks with and without, corrected for weather | No meter | 10%, below the 13 to 16% of careful field tests | Not measured |
| Remaining life | Error in days | No failure data | None set. A target without data would be made up | Not measured |
| Spoken questions | Wrong words, and questions that got the right answer, with our own voices | No such ability | 10% wrong words, 90% right answers | Not measured (task 6) |
| Answers from documents | Right page cited, questions without an answer refused | No such ability | 90%, 95% | Not measured (task 5) |
| Assets and plans | Rooms and assets read correctly from a plan | No such ability | 95% | Not measured (task 7) |
| Pictures and sounds | Labelled staged photos, recorded fans | Never measured | 90% for photos | Not measured (tasks 10 and 11) |
| Model of the building | Things in the export that differ from the running set-up | No export | 0 | 0 by construction: both come from one file (test) |
| Uptime | Share of minutes with a heartbeat over 30 days | Never measured | 99.5% | Not measured |
| Satisfaction, cost, less manual work | People asked, hours noted | Never measured | None set without a real building | Not measured |

**Where they are shown:** the team decided on 2026-12-29 that KPIs do not belong on the dashboard, and the new brief asks for them there. For now the Work page shows one live record that helps an engineer: how many repairs worked and how often the first cause was right. The registry stays in files.

## 7. Limits

- We wrote the hidden faults and the rules, so 97.5% flatters us and real faults will be harder. The "40% before" depends on our mix of cases too. All 5 mistakes were an open window or a very steady room that looked like something else, or a flat that heated up without being noticed. Causes that we did not think of cannot be found.
- The app cannot know the true cause. It learns what a person tells it, and a wrong entry teaches it something wrong.
- There are no user accounts. The log says "staff" and not who.
- A home without a second sensor in a room gives fewer findings, so more often no clear cause. Our real kit is such a home.
- Only faults that last for two looks are investigated. Short ones are not.

**Worth researching later:** how many repairs it takes before counting beats our own weights, and whether findings from several homes can be shared without sharing anything private.
