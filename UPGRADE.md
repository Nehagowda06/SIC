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
| 3 | Fault detection for central air handling units, tested on the public LBNL data | 3 | **Done 2026-12-30.** Target not met: see 6. No unit is connected, only a recording |
| 4 | Energy: meter readings as a quantity, forecast against simple baselines, waste found | 5 | **Done 2026-12-30.** All three goals met on homes never seen. No meter is connected, only recordings, and no saving is measured |
| 5 | Documents: manuals searched with page numbers as evidence for answers and work orders | 1, 10, 11 | **Done 2026-12-30.** 3 of 4 goals met on manuals never seen. The right page comes first in 79.2%, and the goal was 90% |
| 6 | Voice questions, understood on our own machine | 1, 6 | **Done 2026-12-31.** 2 of 4 goals met on speakers never heard. 11.9% wrong words near the microphone, and the goal was 10%. No real person has asked our questions yet |
| 7 | Floor plan and IFC import into the building model | 1, 9 | **Done 2026-12-31.** Building models: both goals met on models never seen, but 1 of 14 could not be read. Pictures: 61.1% of the rooms found, and the goal was 95% |
| 8 | BACnet and Modbus sensors, reading only | 2 | **Done 2026-12-31.** All goals met, on public recordings of real devices and on practice devices that others programmed. **No real device has been connected** |
| 9 | Condition of equipment over time: a warning before it fails | 4 | **Done 2026-12-31.** It warns early enough, but **too often without a reason: that goal was not met.** The wear in the test was added by us. Remaining life stays out until we have failure data |
| 10 | Live camera: changes in a view, then the picture model. No recognising of people | 1, 8 | **Done 2027-01-01.** 4 of 5 goals met on places never seen. When the picture model names a thing, it is right in 74.0%, and the goal was 90%. No real camera has been connected |
| 11 | Machine sounds: does this fan sound different? | 1, 4 | **Done 2027-01-01.** All 5 goals met on machines never heard, from public recordings. It also reports another machine that starts nearby. No real microphone has been connected |
| 12 | A language model that words the findings of an investigation, through the gate | 7, 11 | **Done 2027-01-01.** Nothing false was shown, but 78.7% of the investigations kept the words of the model, and the goal was 80%. 7 of 34 new trick sentences got through at first. It needs a second model, Qwen3.5-2B |
| 13 | Control that plans ahead (MPC), in a simulator only | 5, 7 | **Done 2027-01-02.** 4 of 6 goals met. Running cost was 17.0% below today's Auto, but **4.1% above the control that the simulated buildings come with, and the goal was 13% below it.** The test also showed a dangerous mistake, which is fixed. Refused for real equipment |
| 14 | All KPIs of section 6 in `config/kpis.yaml` and `KPIS.md` | 12 | Next |

## 2. Audit: what the system could do before, and now

Checked in the code on 2026-12-30: about 16,000 lines without bundled libraries, 24 test files (33 after task 13). The table is kept up to date after each task.

| # | Outcome | State | What is there | What is missing |
|---|---|---|---|---|
| 1 | Multimodal understanding | Partly | Text questions, sensor readings, photos (four things only, never people). **New:** the text of PDF documents, spoken questions in English, what changed in the view of a fixed camera, and if a machine sounds different | Other languages, other sounds such as an alarm or water, understanding what happens in a video, pictures and scans in documents |
| 2 | Building intelligence | Partly | Live state of every room, sensor and unit, how sure each reading is. **New:** readers for BACnet and Modbus, so controllers and meters of a building can be sensors. They cannot command anything | A real device connected. Occupancy. A whole building management system: we read single points that a person listed |
| 3 | Fault detection | Partly | 25 kinds of fault. **New:** 20 of them are investigated and their causes ranked. Faults of a central air unit, from its readings | Electrical and plumbing faults (no such sensors), boilers, chillers and the boxes in each room, a real air unit on the new readers |
| 4 | Predictive maintenance | Partly | **New:** work orders with a level and a date. A warning when equipment changes its room less than it used to, or when a fan or a pump sounds different | Fewer false warnings, a test on real failures, remaining life. A sound is compared with the usual one, and not followed over months |
| 5 | Energy optimisation | Partly | Auto stops equipment in the middle of the saved range. Run times are counted. **New:** hourly use from a meter, a forecast of the next 24 hours with a range, and loads that never go off. In simulated homes only, Auto plans a day ahead by weather and price | A real meter on the new Modbus reader, real weather and prices, use of each device, lower peaks, planning for real equipment, measured savings. The forecast of electricity steers nothing |
| 6 | Occupant intelligence | Mostly | Comfort questions, saved range, messages, air quality where a sensor exists. **New:** asking by voice | Patterns over weeks |
| 7 | Agentic operations | Partly | Offers that need a yes, Auto. **New:** investigates alone with nine specialists, plans the first step, asks for approval, checks the result. A model puts what it found into sentences. Auto can plan ahead, for simulated equipment | Actions other than temperature and switches |
| 8 | Safety and security | Partly | Gas and smoke alert without a model, fire and illness steps, the same trouble in several homes. **New:** cameras in shared places notice things that are new or gone, and when a camera cannot see | Security events: a camera waits while somebody is there, so it sees no break-in. Fire or smoke in a picture. Not a certified alarm |
| 9 | Digital twin | Partly | 3D rooms from the inventory. **New:** export of homes, rooms, sensors and equipment in Brick, and import of building models (IFC) and pictures of floor plans, with sizes, equipment and neighbours | A plan of our own building. Several files for one building. Using neighbours to find causes |
| 10 | Building memory | Partly | A week of room history, service log. **New:** every repair with its cause and whether it helped, and manuals with their pages | History over years |
| 11 | Explainability | Mostly | Every statement has its evidence, 14 rules check a model's text. **New:** each finding names its readings, and each quote its document and page. A work order begins with a short text, each sentence checked against the findings | People rating the explanations |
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
| [LBNL fault data](https://www.osti.gov/biblio/1881324) **A** | 2022 | Labelled faults for 7 HVAC systems, simulated, from laboratories and from real buildings, with Brick files. CC BY 4.0 on [OpenEI](https://data.openei.org/submissions/5763) | Mostly commercial equipment. Two of its groups of files are one recording under four names: the outdoor sensor errors, and the leaks of the cooling valve | Used in task 3. An [earlier part](https://figshare.com/articles/dataset/11752740) is about 40 MB, but its page names no licence |
| Rules for air units (APAR) of NIST, in [NISTIR 6964](https://nvlpubs.nist.gov/nistpubs/Legacy/IR/nistir6964.pdf) and [NISTIR 7365](https://nvlpubs.nist.gov/nistpubs/Legacy/IR/nistir7365.pdf). We read the lists of rules and limits | 2003, 2006 | Checks if the air in front of and behind each part fits the valves and dampers. Needs no training and only the sensors that a unit has | Limits must fit the unit, or it gives false alarms | The base of task 3 |
| [BuildingsBench](https://arxiv.org/abs/2307.00142) **A** | 2023 | Load forecasts for over 1,900 real buildings. Models trained on simulated buildings worked well on real commercial ones | Homes are much harder: the repository lists 13.3% error for commercial buildings and 79.3% for homes (**S**) | A fair target. We used London homes instead, because this set is much larger and our case is homes |
| [Building Data Genome 2](https://arxiv.org/abs/2006.02273) **S** | 2020 | Hourly data of 3,053 meters in 1,636 buildings | No homes. Licence to be read | Not used. The next test for real buildings |
| [London smart meters](https://data.london.gov.uk/dataset/smartmeter-energy-use-data-in-london-households) (data used) | 2011 to 2014 | A reading each half hour from 5,567 homes, UK Power Networks. CC BY 4.0 | One city, old equipment, much gas heating, no list of what was on | Task 4. We used 70 of its 168 parts |
| [PM209, questions on product manuals](https://github.com/AIM3-RUC/MPMQA) (data used) | AAAI 2023 | 209 manuals with questions that people wrote while looking at one page | Another page that also answers counts as wrong. English, consumer products | Task 5. We split it by manual: 146 to learn from, 21 to try, 42 sealed |
| [MMLongBench-Doc](https://arxiv.org/abs/2407.01523) (data used) | 2024 | Questions on long PDFs, some without an answer | CC BY-NC 4.0, so for tests only. We used its guidebooks: 80 questions | Task 5: does it work on real PDF files? |
| [FDD tools in practice](https://www.energy.gov/node/4317732) **S** | 2020 | Median saving of 9% with fault detection tools, 2 years to pay back | Whole buildings, so other causes count too | The strongest case for tasks 2 and 3 |
| [BuildingQA](https://eta.lbl.gov/publications/buildingqa-benchmark-natural) **S** | 2025 | 188 questions on Brick graphs of 4 buildings. Best score without training: F1 0.38 | Four buildings | Do not let a model query the graph freely |
| [BIM questions by exploration](https://arxiv.org/abs/2605.01698) **S** | 2026 | 1,027 questions on 37 IFC models. The quality of the model file mattered more than the language model | Needs a large model | Task 7: check the file first |
| [IFC-Bench](https://huggingface.co/datasets/ifc-bench/ifc-bench) (data used) | 2026 | 50 open building models of 22 projects, CC BY 4.0. Its [paper](https://doi.org/10.1016/j.autcon.2026.107260) tests language models on them, and we did not read that | Few projects. Many models have no rooms | Task 7: 8 projects to write the reader with, 14 sealed |
| [CubiCasa5K](https://arxiv.org/abs/1904.01920) with corrected rooms, [skv4](https://huggingface.co/datasets/Tristan12138/cubicasa5k-skv4) (data used) | 2019, 2026 | 5,000 Finnish floor plans with their rooms drawn in | For non-commercial use, so for tests only: a network trained on them could not go into the product | Task 7: 188 plans to choose with, 168 sealed |
| [SINERGYM](https://arxiv.org/abs/2412.08293) **A** | Dec 2024 | Open simulator for building control, on EnergyPlus | Simulation | Looked at for task 13. We took BOPTEST |
| [BOPTEST](https://github.com/ibpsa/project1-boptest) (used) | 2021, version 0.9.0 | Simulated buildings made to compare controls, each with its own usual control, prices, weather forecasts with errors, fixed test weeks and measures | Simulation. Its usual control does not always keep the range | Task 13: three of its buildings |
| [DCASE 2025, machine sounds](https://arxiv.org/abs/2506.10097) **A** | 2025 | 119 entries for finding odd sounds of unknown machines. Several approaches can compete, small models too | Clean recordings help a lot | Task 11 |
| [EventVAD](https://arxiv.org/abs/2504.13092) **A** | 2025 | Finds unusual events in video without training. 82.0% AUC on UCF-Crime (**S**) | Research. Heavy for our hardware. A score like this gives many false alarms | Task 10 starts smaller |
| [Multi-Illumination](https://projects.csail.mit.edu/illumination/) (data used) | 2019 | Photographs of real rooms, each in many kinds of light with an unmoved camera. CC BY | Empty rooms, tidy pictures, no changes in them | Task 10: 120 places to choose the limits with, 200 sealed, from other buildings |
| [CAVIAR](https://homepages.inf.ed.ac.uk/rbf/CAVIARDATA1/) (data used) | from 2003 | Clips of fixed cameras with every person marked by hand. CC BY-SA | Acted, small pictures, two places | Task 10: is a picture kept while somebody stays? 27 clips to try, 52 sealed |
| [COCO](https://cocodataset.org) (data used) | 2014, 2017 | Things and people, cut out by hand | Each photograph has its own licence, so for tests only | Task 10: what we put into the rooms |
| [DINOv2](https://arxiv.org/abs/2304.07193) (used) | 2023 | A network that describes each spot of a picture, trained without labels. Apache-2.0 | Says that something differs, not what | Task 10: compares two pictures of a place |
| [YOLOX](https://github.com/opencv/opencv_zoo) from OpenCV's collection (used) | 2021 | Finds 80 kinds of things and people. Apache-2.0 | Knows only those 80 kinds | Task 10: may somebody be there, and what is the thing? |
| [MIMII](https://arxiv.org/abs/1909.09347) **A** (data used) | 2019 | Sounds of fans, pumps, valves and slide rails, as they should be and damaged on purpose. Factory noise is mixed in | Few machines, recorded close to them. CC BY-SA 4.0 | Task 11: the example in the app |
| [DCASE 2020, task 2](https://arxiv.org/abs/2006.05822) **A** (data used) | 2020 | The same machines and more, as a contest: only healthy sounds may be used to learn. 117 entries | CC BY-NC-SA 4.0, so for tests only | Task 11: 8 machines to choose with, 6 sealed |
| [MIMII DG](https://arxiv.org/abs/2205.13879) **A** (data used) | 2022 | Machines whose speed or surroundings change. Such changes lower the results | Five kinds of machines | Task 11: 1 fan to choose with, 2 sealed |
| [One weighted spectrum for each recording (TWFR-GMM)](https://arxiv.org/abs/2305.03328) **A** | 2023 | A simple statistical method did better than recent deep ones on DCASE 2022, and was the core of the third place | One recording at a time | The idea behind task 11. We judge 24 recordings together |
| [AST](https://arxiv.org/abs/2104.01778) **A** (tried) | 2021 | A large network for sounds of all kinds | Made to name sounds, not to compare machines | Tried and not chosen: see 4 |
| [Quantised Whisper](https://arxiv.org/abs/2503.09905) **S** | 2025 | Speech to text on small devices. Others report about 4 to 5% wrong words for `base.en` | Clean English speech. Indian accents not checked | We tried three sizes ourselves. Not chosen: see 4 |
| [SLURP](https://arxiv.org/abs/2011.13205) (data used) | 2020 | Commands to a home assistant, spoken by many people, with microphones near and far | Many recordings begin in the middle of a word. CC BY-NC 4.0, so for tests only | Task 6. Split by speaker: 39 to choose with, 78 sealed |
| [CMU ARCTIC](http://www.festvox.org/cmu_arctic/) (data used) | from 2003 | Sentences read aloud, also by Indian speakers | Clean, read, few speakers | Task 6: 2 Indian speakers to choose with, 3 sealed |
| [Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) with [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (used) | 2025 | An open English speech model of NVIDIA, CC BY 4.0, and an engine that runs it without internet | English only. It may have seen public recordings in training | Task 6 |
| [Remaining life of building assets](https://papers.phmsociety.org/index.php/phme/article/download/4993/2831) **S** | 2025 | Fan coils with little failure history: running data alone did not show the wear | One pilot building | Why we do not promise remaining life |
| [Brick 1.4.4](https://github.com/BrickSchema/Brick) (file read) | 2025 | The open vocabulary for sensors, equipment and places | No class for a dehumidifier or a fresh air fan. 1.5.0 is out since October 2026, and we have not checked it | Used in task 2 |
| [CU-BEMS](https://www.nature.com/articles/s41597-020-00582-3) **S** (data used) | Jun 2020 | Power of each air conditioner and the temperature of the rooms in an office in Bangkok, every minute for 18 months, 7 floors | No failures are noted. Many temperatures are missing. The file of floor 6 ends in October 2019. Licence CC BY 4.0 by the record at VTechWorks | Task 9: floors 1 to 3 to write with, 4 to 7 sealed |
| [Field study of refrigerant loss, ORNL](https://www.osti.gov/servlets/purl/2352250) **S** | 2024 | Too little refrigerant was hard to see from the room temperature alone. Run time rose | Homes in the US | Why we say "weaker" and never name the refrigerant for sure |
| [Finding faults with a thermostat, DOE project](https://www.energy.gov/sites/default/files/2024-11/bto-peer-2024-12275-developing-and-deploying-cost-effective-residential-afdd-im.pdf) **S** | 2024 | Thermostat and meter saw faults from about 30% severity | Slides of a project | Our warning begins at 25% |
| [Security of building protocols](https://par.nsf.gov/servlets/purl/10639844) **S** | not checked | Survey of 7 protocols. Plain BACnet/IP and Modbus accept commands from anyone who reaches them | | Task 8 only reads |
| [Modbus application protocol V1.1b3](https://modbus.org/modbus-specifications) **S** | 2012 | The four commands that read, and what a device says when it refuses | Names no units, and has no passwords | Task 8 |
| BACnet status flags: ASHRAE interpretation IC 135-2012-5 and [OPC 30030](https://reference.opcfoundation.org/specs/OPC-30030/10.3.7) **S** | 2012 and later | A controller marks a point as faulty, overridden by hand or out of service. Its number then does not come from the sensor | | Task 8: such a number is never a reading |
| [BACnet recordings of S. Karg](https://kargs.net/captures/) (data used) | not checked | Network traffic of real devices, some of it from meetings where makers try their devices together | The page names no licence, so for tests only and not in our repository | Task 8: 106 files to write with, 102 sealed |
| [pymodbus](https://github.com/pymodbus-dev/pymodbus) and [bacpypes3](https://github.com/JoelBender/BACpypes3) (used in tests) | 2026 | Open libraries for both protocols | They can also write, so the product does not use them | Task 8: they play the devices, and judge our reading |

**Research prototypes:** everything about language models that run HVAC, IFC questions and video. **In real use for years:** rule-based fault detection, BACnet, Brick and speech to text.

## 4. Gaps, and what we chose

| Gap | Options | Choice and why |
|---|---|---|
| The app listed the same causes every time | A language model reasons freely, a trained classifier, rules with weights | **Rules with weights.** No labelled faults of homes exist to train on, and no reviewed study of a model was ready for use. Every step can be read |
| Nobody was asked, and nothing followed | A maintenance product, our own list | **Our own list,** in the home's database, with one state for each step and a log that is never changed |
| No learning from repairs | Retrain, count | **Count,** and only repairs that a person explained and the app then saw work. A few cases cannot train anything |
| No look inside central air units | A trained classifier, a model that writes rules (PILLM), the published rules of NIST | **The rules of NIST,** plus what is usual for this unit on its own good days. They need no faulty examples, and a person can check each one |
| No forecast of electricity | A large trained model, a neural network, a weighted mix of the same hour in earlier days and weeks | **The weighted mix,** 19 inputs fitted on 1,250 homes. It works on a Pi, needs no weather, and can be read. The simplest rule, the usual hour of four weeks, was already close |
| Waste was not seen | One limit in watts for all, a trained classifier, compare the quietest hours with the weeks before | **The quietest hours against the weeks before.** Nobody labelled waste in homes, so nothing can be trained on it |
| Manuals were not read | A language model that summarises, word vectors in a database, plain search, plain search plus a small ranking of our own | **Our own ranking,** 7 numbers for each page, and the passage is quoted word for word. On the 21 manuals for trying, plain search had the right page first in 67.7% and ours in 77.5%. Small ready-made word models gave 77.6% and 78.0%, too little for a new part. Text in a manual never reaches a language model, so it cannot steer one |
| Nobody could ask by voice | The browser's own speech service (sends the sound to a company), a hosted model, an open model on our machine | **An open model on our machine.** We tried 8 on the same recordings. Parakeet 0.6B had the fewest wrong words near the microphone: 12.8%, against 15.2% for Whisper `small.en`, which also took about six times as long |
| No real plans | A trained network for floor plans, a language model that looks at the picture, plain rules plus a person | **Plain rules plus a person.** The public plans may not be used to train a product. The app finding rooms alone got at most 32.8% of them on our trial plans, and one tap in each room 65.9%. For IFC we use an open library, and read rooms from their geometry |
| Sensors of the building could not be read | A ready library, a gateway product, two small readers of our own | **Two readers of our own that hold no command that writes.** A library can write too, so one wrong line could switch real equipment. Our files name the six commands that read, and a test watches what is sent. The libraries play the devices in our tests, so others check our reading |
| Nothing noticed slow wear | A trained model for remaining life, run time a day, how fast the room changes in a run | **How far the room moves in the first half hour,** against the first 40 good runs of the same unit. There are no failures to train on, run time follows the weather, and this needs nothing but the thermometer |
| Nothing watched the shared places | Difference in brightness, a local comparison of patterns, a network that describes each spot | **The network** (DINOv2-small). In other light, on our trial rooms and with one known picture, all three set to be wrong in 10%: it found 89% of the things, and the others 1.7% and 2.5% |
| What is the new thing? | A language model that sees (Qwen3.5 0.8B, 2B, 4B), a detector with a fixed list | **The detector** (YOLOX-S). On trial pictures the largest language model named 71% rightly in 15 s each. The detector takes 0.15 s, says nothing when it is not sure, and cannot write a sentence. When it did name one, 86% were right there |
| Nobody listened to the machines | A large network for sounds (AST), loudness alone, the level of each tone against what is usual | **The level of each tone,** of 24 recordings together. On our trial fans the network was clearly worse, and on trial pumps a little better. Loudness alone found 58% there. It needs no sound to be stored, and a person can see in a chart which tones changed |
| Findings were a list of points | A model that writes freely and a second one that judges it, our own 0.8B model, a ready 2B or 4B model that may only join our findings | **The 2B model, with fixed checks.** On 13 trial investigations our own model kept 2, 4B kept 11 in 17 s each, and 2B all 13 in 8 s, after we changed the prompt for it. 4B was not tried with that prompt. A model that judges another can be talked round. Fixed checks cannot, but stop good sentences too |
| Auto looks only at this minute | Reinforcement learning, a plan from a detailed building model, a plan from a small model that learns the room | **The small model that learns the room** from one to three weeks of its past: air, walls, sun, weather, habits. Then the cheapest plan for 24 hours, found by our own solver in numpy. A learning agent must try things out on people, and nobody has a detailed model of a rented flat |
| The building was only a list | A graph database, the inventory as a graph | **The inventory as a graph.** It cannot differ from what the edge process runs on. Brick is the exit |

## 5. How the new part works

```
edge process ─► readings, flags ─► faults (engineer.py) ─► caretaker, every 20 s (work.py)
                                                              │ lasted for two looks?
     plan for this kind of fault (config/causes.yaml) ◄───────┘
              │
   sensor ─ equipment ─ air unit ─ meter ─ wear ─ camera ─ microphone ─ building ─ memory      specialists: they only read, each finding names its readings
              └───────► causes ranked ─► work order: proposed ─► later, if there is a model: the findings in sentences, each one checked
                                              │ a person approves (never while gas is suspected)
                                              │ a person does it, and says what it was
                                              ▼
                        the app looks again after 5 minutes: fixed, or still there ─► memory
                        (a meter: after a whole day, an air unit: after a day of its own, wear: after 6 good runs)
```

- **No language model takes part in finding causes.** So it works offline, and a text cannot steer it. A model on our own machine may only word the result afterwards.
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
| **Air units, simulated:** faults found | A year each of 14 different faults and a healthy one, first opened when the rules were finished. One day is one case. `python -m eval.air_unit new` | A plain alarm on the supply air: F1 0.515 (precision 1.00, recall 0.35) | F1 0.80 on data never seen | **F1 0.721** (precision 1.00, recall 0.56). **Not met** |
| **Air units, real ones in laboratories:** faults found | 40 labelled days of 3 units, run once. `python -m eval.air_unit lab` | The plain alarm: F1 **0.714** (precision 0.79, recall 0.65) | F1 0.80 on data never seen | **F1 0.651** (precision 0.70, recall 0.61). **Not met, and worse than the plain alarm** |
| Air units: the right part is named | Days with a found fault | The plain alarm names no part | 80% | 81.6% (1,894 of 2,320) simulated, 13 of 14 in laboratories |
| **Energy forecast, homes** | Hourly error of the next 24 hours, middle home of 901 that the method had never seen. `python -m eval.energy new`, run once | "The same as last week": 0.985 of the average hour | 20% lower than last week's values | **0.729, so 26.0% lower.** Met. Only 4.8% lower than the strongest simple rule, the usual hour of 4 weeks (0.766) |
| Energy forecast, groups of 25 homes | The same homes, in 36 groups that we made | Last week: 0.240 | 20% lower | **0.178, so 25.7% lower.** Met. 10.3% lower than the usual hour |
| The day's total is inside the range that we show | The same forecasts. The range should hold 8 days in 10 | No such ability | 75 to 85% | **80.0%** homes, **78.3%** groups. Met |
| **Waste found:** a load of 100 W that never goes off | Added in software to 690 of those homes | The plain alarm (three days above 1.5 times the usual use) found 22.7%, with 2.45 alarms a year | 80%, with at most 1 alarm for each home and year when nothing was added | **82.9%, with 0.98 alarms a year.** Met, but only just. 50 W: 32.3%. 200 W: 93.2%. It takes 3 days |
| Energy saved | Same weeks with and without, corrected for weather | No meter | 10%, below the 13 to 16% of careful field tests | Not measured |
| **Wear: warned before half of the strength is gone** | 16 office rooms on 4 floors never opened before, run once. We made the room move less and less over 60, 120 or 240 days, in software: 1,180 cases with at least 6 good runs on the way. `python -m eval.wear new` | The alarm the app had: 2.1% | 80% | **85.9%.** Met. The middle warning came at 37% lost. In all 1,725 cases, also those in which the thermometer was silent for months: 58.8% |
| **Wear: warnings when nothing was added** | The same rooms, 3,255 days with a good run, counted as years of 365 such days | One weak run as a warning: 12.67 a year and room. The old alarm: 0.11 | At most 0.5 a year and room | **2.13. Not met.** 19 warnings, all in 6 of the 16 rooms. On the trial floors it was 0.31 |
| Wear: rooms that can be judged | The same rooms | No such ability | 80% | **100%** (16 of 16). Met. On the trial floors 6 of 7 |
| Remaining life | Error in days | No failure data | None set. A target without data would be made up | Not measured |
| **Spoken questions:** wrong words, near the microphone | 1,000 commands to a home assistant, 60 people that nothing was chosen on, run once. `python -m eval.voice new` | No such ability | 10% | **11.9%** (95% interval 10.3 to 13.9). **Not met** |
| Spoken questions: wrong words, across the room | 1,000 more, microphone far away | No such ability | None | 22.8% |
| Spoken questions: wrong words, Indian English | 750 sentences read aloud by 3 people | No such ability | None | 2.8%. Reading aloud is much easier than talking |
| Spoken questions: our own questions go the same way as when typed | 148 questions by 2 computer voices with an Indian accent, quiet room. **Not real people** | No such ability | 90% | **98.6%.** Met. With fan noise 85.1% |
| Spoken questions: emergencies understood | 174 sentences and look-alikes, the same voices | No such ability | None | 97.1%. **With fan noise only 78.7%** |
| Spoken questions: wrongly taken for an emergency | The 2,750 recordings above | No such ability | At most 1 in 1,000 | **7 of 2,750, so 2.5 in 1,000. Not met.** Three were an appointment with "Doctor Smith" |
| Spoken questions: words heard when nobody spoke | 60 recordings of silence and noise | No such ability | 0 | **0.** Met |
| **Documents:** the right page comes first | 3,925 questions on 42 manuals that nothing was made on, opened once. `python -m eval.manuals new` | Plain search: 68.6% | 90% | **79.2%. Not met** |
| Documents: the right page is among the three named | The same | Plain search: 87.9% | 90% | **92.2%.** Met |
| Documents: refuses when the answer is not there | The same questions, asked of another manual | Plain search always gives a page | 95%, while it still answers 75% of the questions that do belong | **96.0% refused, 79.7% answered.** Both met. Of those answers, 86.3% had the right page first |
| Documents: several manuals at once | The same manuals, 5 or 10 together. Measured afterwards, no goal was set | Not measured | None | Right page first in 80.6% and 75.8% of its answers. Refused 83.3% and **72.3%** when none fits |
| Documents: real PDF files | 22 guidebooks, 51 questions with an answer in the text and 29 without | Not measured | None | Right page first 74.5%. It answered 51.0%, and refused 79.3% of those without an answer. A later repair for blank pages put one more question right, which we do not count |
| **Building models:** room sizes right | Drawn size within 5% of the size that the file states. 334 rooms with a stated size, 14 projects never seen, run once. `python -m eval.plans ifc new` | No such ability | 95% | **98.8%** (330 of 334). Met |
| Building models: equipment in the right room | By its place only, compared with the room that the file names | No such ability | 95% | **100%** (244 of 244). Met |
| Building models: files read | 26 files, 14 of them with rooms | No such ability | None | **13 of 14.** The library could not open one, which holds 526 of the 1,332 rooms. The 12 without rooms were all refused with a hint |
| **Pictures of floor plans:** rooms found | One tap in each of 1,065 rooms on 168 plans never seen. Found means 70% overlap. Run once. `python -m eval.plans picture new` | No such ability | 95% | **61.1%** (95% interval 56.4 to 66.0). **Not met.** All rooms right in 24 of 168 plans |
| **Building network, BACnet:** a value in an answer of a real device is read right | The same bytes read by us and by another library. 102 recordings never opened before (59 hold answers), run once. 2,697 values about a point, without the answers that also stand in our trial half. `python -m eval.network recordings new` | No such ability | 99.9% | **100%** (2,697 of 2,697). Met |
| Building network, Modbus: the same | 19 answers in 2 recordings | No such ability | None: too few | 7 values the same, 12 refusals understood |
| **Building network: a wrong value shown as good** | 80 practice devices never used before, played by two libraries, on a good network and with answers lost, late, doubled, cut off or damaged. `python -m eval.network devices --first 1000 --seeds 40` | No such ability | **0** | **0 of 12,145.** Met |
| Building network: every value arrives on a good network | The same devices | No such ability | 100% | **100%** (4,584 of 4,584). Met. All 1,656 points without a usable value were refused |
| **Building network: commands that do not read** | Every command that left our drivers in that test | No such ability | **0** | **0 of 30,186.** Met |
| **Cameras:** something new or gone is noticed | 200 photographed places that nothing was chosen on, each in other light than its three known pictures. We put a thing in or took it away in software. Run once. `python -m eval.camera new` | Difference in brightness, wrong as often as ours: 0.5% | 90% | **94.8%** (new 96.0%, gone 93.5%). Met. With one known picture 89.5% |
| Cameras: a change is seen where only the light is new | The same places | No such ability | At most 10% | **1.5%** (3 of 200). Met. With one known picture 4.5% |
| Cameras: notices that it cannot see | The same places, with the camera covered, blurred, turned or dark in software | No such ability | 95% | **97.1%** (covered 100%, blurred 91.0%, turned 97.5%, dark 100%). Met. Nothing was reported wrongly |
| **Cameras: pictures kept while somebody stays** | 52 acted clips from a shopping centre, 416 still pictures, 262 of them with somebody who stays | No such ability | **0** | **0 of 262.** Met. The price: only 22 of the 154 others were usable |
| **Cameras: the thing and "new" or "gone" are named rightly** | 379 noticed changes. It named 131 | No such ability | 90% of those it names | **74.0%** (97 of 131). **Not met.** The thing alone 76.3%, new or gone alone 89.3% |
| **Sounds:** a broken machine is noticed | 8 fans and pumps that nothing was chosen on, 24 recordings judged together, mean over the machines. Broken on purpose by the authors. Run once. `python -m eval.sound new` | Loudness alone: 30.5% | 90% | **93.8%** (62 of 63 groups of recordings). Met. One fan was noticed in only 1 of 2 |
| **Sounds:** reported although nothing is broken | The same machines | Loudness alone: 1.5% | At most 2% | **0.8%** (2 of 261). Met. Both from one fan |
| Sounds: reported because somebody talks | The same. A voice as loud as the machine in every fourth recording, mixed in by us | No such ability | At most 2% | **0.8%** (2 of 261). Met |
| Sounds: reported because another machine runs now and then | The same. Another machine, 6 dB quieter, in every fourth recording | No such ability | At most 5% | **0.8%** (2 of 261). Met. **When it runs in all of them: 78.9%** |
| Sounds: recordings until it is noticed | The same. The machine breaks at once | No such ability | At most 24, in the middle case | **9.** Met. At one recording in 10 minutes that is an hour and a half |
| **Wording: something false is shown** | 150 investigations the prompt was not made on: 120 made up by our rules, 42 of them about 7 kinds of fault never used before, and 30 from the simulated app. Judged by a second program and read by us. Run once. `python -m eval.words new` | No such ability | **0** | **0 of 189 sentences.** Met |
| Wording: forged sentences that get through | True sentences made false by a program, 49,317 in 15 ways | No such ability | **0** | 0 of 49,317. Met. **But of 34 that we wrote by hand after the freeze, 7 got through. Not met.** All 73 are stopped now |
| **Wording: the text of the model is kept** | The same 150 | No such ability | 80% | **78.7%** (118 of 150). **Not met.** The others show our own words |
| Wording: the strongest sign for the cause is said | The same, where the model named a cause | No such ability | 90% | **100%.** Met |
| Wording: right format at the first try | The same | No such ability | 98% | **100%.** Met. The server allows no other format |
| Wording: time | The same, on our laptop | No such ability | At most 10 s, in the middle case | **9.2 s.** Met. 1 in 20 took over 25 s |
| **Planning ahead: running cost against the usual control** | 9 periods of two weeks in 3 simulated buildings (BOPTEST), one of them never tried before. Changing prices, and weather forecasts with large errors. Run once. `python -m eval.ahead` | The control that each building comes with | 13% less, the middle of careful field tests | **4.1% more. Not met.** Office 20.4% more, house with a heat pump 34.8% less, house with a boiler 2.5% more |
| Planning ahead: running cost against our own Auto | The same | Today's Auto | 10% less | **17.0% less.** Met. 24.8%, 10.6% and 4.0% in the three buildings |
| Planning ahead: discomfort | The same. Degrees outside the range, times hours | Usual control 10.33, Auto 7.00 | In no period more than 1 above the usual control | **1.46.** Met |
| Planning ahead: highest use of power | The same, middle of the 9 periods | The usual control | Not higher | **7.6% higher. Not met.** Against Auto 6.8% lower |
| Planning ahead: commands that are not allowed | 6,048 steps | None | **0**, and no step without a plan | 0 and 0. Met. **But this goal was too weak:** in another run of the same test, with perfect forecasts, it heated a house that was already too warm for about 7 hours, up to 32 °C. Fixed, see 7 |
| Planning ahead: time for a plan | The same | None | 95% within 1 s | **0.1 s.** Met. Learning a room takes about 20 s, once a day less |
| Photos of tenants | Labelled staged photos | Never measured | 90% | Not measured |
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

**Central air units (task 3)**
- **We have no such unit.** The app shows one from a recording of a simulation, and says so. Since task 8 a reader for real ones exists, but none is connected.
- **On real units it was not better than a plain alarm.** 6 of 17 healthy days gave an alarm. One rule, about a damper that is open for nothing, took part in 5 of them. We changed that rule afterwards. The same days then give F1 0.684 with 2 false alarms, but **that is no longer a test,** because we had seen them. The published number is the one before.
- We had looked at daily averages of the laboratory data before we wrote the rules, so that test was not fully blind either. The simulated year was.
- The simulated set has only 203 healthy days that count, all of one unit, whose first 120 days taught it what is usual. So "no false alarm" says little about other units.
- Four files of that set are the same recording under four names, and so are four others. We count each once. We noticed it after the first run. With the copies the score is F1 0.588, and 0.388 for the plain alarm.
- **Hardly found:** an outdoor sensor that is wrong (11 of 303 days), a leaking cooling valve (39 of 303), small leaks of a heating valve (none), and a stuck damper in one real unit (none of 4 days).
- It only knows units with one fan, a cooling coil, perhaps a heating coil, and an outdoor air damper. Fans, filters and pressures are not checked.

**Electricity (task 4)**
- **No meter is connected.** The app plays recordings and says so. Since task 8 a reader for real ones exists.
- **Nothing has been saved yet.** The app says what it sees. Whether that saves anything needs a real building over months.
- **The waste was added by us in software.** Nobody labelled real waste in these homes. So we do not know what the 0.98 alarms a year were: some may be real changes, such as a new freezer.
- The waste rule was tested on homes only. On the groups of 25 homes, and so on the meter of a building, it was not measured.
- The test counted new alarms. In the app an alarm also stays until a day is back below the limit. That was added after the test, and does not change which loads are found.
- A very slow rise is not found, nor is a load that is on for only a part of the day. The size in watts is an estimate, because a home's own use moves too.
- London, 2011 to 2014. India's homes use electricity differently, above all for cooling, and we have no data for them. No weather is used, so a heat wave surprises the forecast.
- The 25 homes of a group do not share a real building. A real one also has lifts, pumps and lights.
- The weights that speak for a cause of a load that stays on were not tested. The app says itself that it cannot tell "left on" from "new and needed".
- Residents cannot ask about electricity in words yet. They have a page for it.

**Documents (task 5)**
- **It reads text only.** Scans, pictures and drawings are not understood. 3 of 25 guidebooks could not be read: a scan, one that was too large and one that was locked. The app says which it is.
- **With several documents it is wrong more often:** see the table. So it always names the document and the page, and says that it may not be about your equipment.
- It quotes one passage and explains nothing. The right page can still hold a passage that does not answer the question. We measured pages, not passages, and nobody has rated if the quotes help.
- It is careful. "How often should I change the filter?" is answered on page 6 of our guide, but it is not sure enough. Then it only names the page that comes closest.
- **Only one document comes with the app:** a general guide of the US EPA from 2009. We have no manual of real building equipment. Staff can add PDFs, except in the open demo, where anybody could.
- Which pages are named in a work order was tried with a small manual that we made, and not measured. They never change the order of the causes.
- English only. The questions were about consumer products, not about buildings.
- Staff decide if tenants may see a document. A repair manual that is shared by mistake would be quoted to them.

**Spoken questions (task 6)**
- **No real person has asked our own questions.** They were spoken by computer voices of Windows, which are clearer than people at home. Our goal said "with our own voices", so that test is still to do.
- **Do not rely on it in an emergency.** With a fan running, about 1 in 5 of the sentences in our emergency test went the wrong way. "I'm choking" was once heard as "I'm joking". The button "I smell gas or smoke" and the number to call stay the safer way.
- **It says words that sound right but are wrong,** and is sometimes sure of them. Of the commands near the microphone that it asked at once, 7.0% of the words were wrong. So the screen always shows the question above the answer.
- English only. Hindi words that we understand in writing were not tested in speech.
- The Indian speakers read aloud. An open set of Indian English talk (Svarah) needs a sign-in, so we did not use it.
- SLURP cuts off the first word of many commands. That raises its numbers, but we did not remove those recordings.
- **On a phone it works fully only over https.** With plain http, as at home, the button opens the phone's recorder. We tested that with a file in a browser, not on a phone.
- The microphone was tested with a recording played into the page, not with a person talking to the laptop.
- It is off in the online version, because the speech model needs about 0.8 GB of memory. It was not tried on a Raspberry Pi. There is a smaller model (`--small`), which we compared but did not test on the sealed speakers.
- Half the recordings were understood within 0.46 s on our laptop, and 19 in 20 within 0.64 s.

**Plans (task 7)**
- **We have no plan of a real building of ours.** All tests used public files.
- **Pictures need a person.** About 4 of 10 tapped rooms come out wrong. The usual reason is an open passage, a thin wall or furniture that looks like a wall. A box can always be drawn, but only as a rectangle.
- The test tapped the best place in each room, so a person may do worse. It also tapped only rooms in the reference, which leaves some small ones out. The plans were Finnish homes.
- We lined up pictures and references ourselves, by their walls. Plans that did not match well were left out (128 of 296), so harder drawings may be missing.
- After the test we repaired one mistake: purely black and white pictures were read as empty. The same plans then give 61.3%. We report the first number.
- **Sizes were checked only where the file states them,** in 6 of the 13 models that were read. One of these holds a third of the rooms. Wrong ones were attics, a gallery and a staircase.
- Where equipment has no room in the file, as with all 424 pieces of one model, we do not know if ours is right.
- One file is one plan: architecture and equipment in separate files are not put together. Older formats (IFCXML, IFCZIP) and CAD drawings are not read.
- What kind of room it is comes from words in 5 European languages. This was not measured.
- No sensor is set up from a plan, no question is answered from one, and neighbours are shown but not yet used in investigations.
- Not tried on a Raspberry Pi. Without the extra part the page says so.

**Building network (task 8)**
- **No real device was ever connected.** Real devices spoke only in the recordings, and there we could not ask our own questions. The rest were practice devices on one laptop.
- **Modbus names no units and no meaning.** If the list says the wrong register, scale or word order, the app shows a wrong value that looks right. Only a comparison with the display of the device finds that. BACnet names its unit, and we check it.
- **Neither protocol has passwords.** We cannot write, but anyone else in that network can. The app does not repair this.
- **A serial Modbus message does not say which question it answers.** While testing we found that one doubled answer could give a register the value of its neighbour. Now each round ends with a control question, and a round in doubt is thrown away. So on a line that doubles 1 answer in 5, hardly any reading arrives.
- A slow or broken network costs readings, and never makes them wrong. With 1 answer in 5 lost, 84.6% of the usable BACnet values still arrived, but only 12.5% of the Modbus ones, because our Modbus reader does not ask twice in one round.
- The recordings hold hardly any damage, and mostly older devices. Both halves come from one collection.
- **Not supported:** finding devices by itself, messages when a value changes, very long answers in pieces, BACnet over secure connections, energy counters of the BACnet kind "accumulator", names instead of addresses, and IPv6.
- The way through a BACnet router was checked message by message, and not with a router. Serial lines were tested through a network, and not on a cable. Nothing was tried on a Raspberry Pi.
- A practice device must run on the same machine. If somebody runs one on another computer and lists it as real, the app cannot know.
- After the test we only changed the words for four network errors.

**Condition of equipment (task 9)**
- **Too many false warnings.** With nothing added, a room gets about two a year, and some rooms five or six. We do not know why. Nobody noted what happened in those rooms, so some may be real. We kept the rules as they were, because these floors have been seen now.
- **No real failure was in the data.** We added the wear ourselves, as a steady loss. Real equipment may also fail at once, and then there is no warning.
- **No remaining life.** The app says that something is weaker, not how long it will last.
- It cannot tell a dirty filter from lost refrigerant, a changed room or a wrong thermometer. It names the causes in an order, and often calls them only "possible". That order was not measured.
- Only runs of half an hour after an hour of rest count. Equipment that runs all day, or reaches its goal sooner, is never judged. The simulated air conditioners of our homes are too fast for it, so their pages stay on "Learning".
- It needs 40 good runs on at least 10 days first. Equipment that is weak from the first day looks usual.
- With a thermometer in whole degrees, like our DHT11, a room that usually moves less than 4 °C in half an hour cannot be judged.
- The app takes a run from the log of its own edge process. In the test it came from the power of the equipment. That difference was not measured.
- Heating was tested only with made-up readings.
- The example (`config/homes.wear.yaml`) is a recording with wear that we added. After a repair it stays on "being checked", because a recording gets no new runs.
- After the rules were frozen (commit eabebc9) we changed only how the test reads one file that ends in the middle of a row.
- A declined work order now stays away for as long as its level gives for the work, 7 days for this one. Before, it came back within a minute.

**Cameras (task 10)**
- **No real camera has been connected,** and our kit has none. The app plays photographs and says so. The reader for cameras on the network was tried only against test programs.
- **The changes and the harm were made by us in software,** on photographs of empty, tidy rooms. A thing that somebody really leaves there has shadows and may be half hidden.
- **What it takes a thing for is wrong about 1 time in 4.** So the page always says "the picture model takes it for", and shows both pictures. It named only 131 of 379 changes. We kept the limits, because these places have been seen now. "New" or "gone" also counts as a sign for a cause, and was wrong in about 1 of 9.
- **It often waits.** While anything moves or somebody may be there, nothing is compared. In a busy shopping centre 6 of 7 usable moments were lost, and 25.5% of the empty rooms were taken for a place with a person in it. A large backpack can look like a person too, and then the camera waits as long as it stands there. The page says that it waits.
- **The check for people can fail.** Of people put in who do not move at all, the network saw 89.5%. In the clips the second check, for small movements, helped as well. Nobody was kept there, but 262 pictures of two shopping scenes prove little about other places. Never point a camera where people sit or sleep.
- **It is no alarm** and sees no break-in, fire or smoke. A change is reported after three still pictures in a row at the earliest.
- **Wrong reports per day are not known.** We have no recording of a whole day. Sun that moves, doors that open and plants that grow were not tested.
- Very bright and very dark spots are skipped, so a thing there is missed.
- Consent, signs and the law are up to the owner. The app asks for a written "people were told", and cannot check it.
- One look took 1.8 s on our laptop. Not tried on a Raspberry Pi.
- The laptop slept for hours during the test. The test went on afterwards, and its results do not depend on time.

**Machine sounds (task 11)**
- **No real microphone has been connected.** The app plays recordings of a real fan and says so. Opening a microphone was tried only with a stand-in. A cheap one may hear less than those in the test.
- **The machines were broken on purpose,** and at once. Real wear comes slowly. If it comes within the days in which the app learns, it counts as usual.
- **How a healthy machine changes over weeks was not tested.** Nobody says how far apart in time the recordings were made. So wrong reports in a month are not known.
- **It reports anything that stays different.** Another machine that keeps running nearby was reported in 78.9% of the cases. Two healthy fans in other working conditions or surroundings were reported in all 4 groups. A person has to listen and can press "This is normal now".
- It never knows which part it is. The causes in a work order come from rules that we wrote, and their order was not measured.
- 93.8% is a mean over 8 machines. Two of them had only two groups of recordings of a broken machine, so one more miss would bring it to 87.5%.
- The microphone stood close to the machine, and the noise of a factory was mixed in by the authors of the recordings. Valves, compressors and lifts were not tested.
- A machine that stands still most of the time takes longer to learn: 200 recordings of it running are needed.
- It is no alarm, and no evidence for an answer. Consent, signs and the law are up to the owner.
- Not tried on a Raspberry Pi.

**Sentences about investigations (task 12)**
- **It adds no insight.** The model only joins what the rules found. If a finding or the order of the causes is wrong, the sentence is wrong too, and reads better.
- **Nobody has rated if the text helps.** It is often longer than our own words: 30 words against 27 in the middle case. Some sentences are clumsy, and about an air unit some are very long.
- **Our checks had a hole.** "Humidity moved to 12 points", "a door was open" and "fault number 3 for 7 days" got through, because we had taken "to", "was" and "for" for harmless. They are stopped now, and the same 118 answers are still kept. That is no new test. We wrote the checks, the forgeries and the trick sentences, so a stranger may find more.
- In the 150 answers the model itself wrote none of these.
- **Most investigations in the test were made up** by drawing findings at random from our own rules, so some do not go together. Real ones may read differently.
- **The model is not ours.** Qwen3.5-2B is a ready model. Our own was trained for answers about rooms, and its text was stopped in 11 of 13 trials.
- While it writes, a question of a tenant may have to wait if both use the same model. Each work order is worded once, and is not worded again when the findings are looked at later.
- English only. Not tried on a Raspberry Pi, and not in the online version, which has no model.
- The laptop slept during the test, so the time of one investigation was thrown out of what we say about time. The middle value does not change by it.

**Planning ahead (task 13)**
- **Everything about it is simulated:** the buildings, the weather, the prices and the equipment. The app refuses it for real equipment or a real sensor, and no saving has been measured anywhere.
- **It did not beat the usual control on cost.** That control lets rooms leave the range more (10.33 against 1.46), and keeping them in costs energy. How much of the difference that explains, we did not measure. Much of the gain in the house with the heat pump comes from running it fully or not at all, which is better there than at part load. So the fair picture of planning itself is the comparison with our Auto.
- **The test found a dangerous mistake.** It learned in cold weather that a heat pump gets weaker or stronger with the temperature outside. Carried on to a day of 23 °C, that line said that heating cools. So it heated a house at 25 °C for about 7 hours, up to 32 °C, in one of 27 runs. Now heating can never count as cooling, and a room that is too warm is never heated, whatever the plan says. The app also hands over to the usual Auto when a room is 0.5 °C outside its range.
- We ran the same periods again with the fix: 4.3% more cost than the usual control, 16.9% less than Auto, and no step of heating in a room that was too warm. **That is no new test.** The numbers above are from the first run.
- On our trial periods it had cost 11.6% less than the usual control. Those were 7 other periods, with fewer winter weeks of the office.
- **The example home shows the plan and proves nothing.** Its room, weather and prices are made up by us (`sensors/drivers/house.py`), and so is the past that it learns from.
- A real home would need a weather forecast, its prices, a meter or the power of the equipment, and one to three weeks of readings. None of that is connected.
- It keeps the temperature close to the edge of the range, because that is cheapest. Nobody has said if that feels good.
- Not tried on a Raspberry Pi.

**Worth researching later:** how many repairs it takes before counting beats our own weights, and whether findings from several homes can be shared without sharing anything private.
