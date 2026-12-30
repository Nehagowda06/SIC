# Our own models

We made two, for two different jobs:

| Model | Job | Made from |
|---|---|---|
| [Sureness network](#1-the-sureness-network) | How sure are we of this reading? | **Nothing.** Our own design, trained by us |
| [Language model](#2-the-language-model) | Word the answers | Qwen3.5-0.8B, fine-tuned by us |

## 1. The sureness network

A cheap sensor can be wrong without saying so. For each temperature and humidity, this network gives **a range that most likely holds the true value,** and **the chance that the sensor is further off than its datasheet allows.** The app turns that into "Quite sure", "Fairly sure" or "Not sure" (`config/rules.yaml`, `certainty`).

It is a one-dimensional convolutional network (CNN) with 41,732 numbers for each quantity. It looks at the last two hours, minute by minute, at the same quantity in the other rooms, and at **when the equipment in the room ran.** A sensor that follows the air conditioner has shown that it works. It is trained in [doubt.ipynb](doubt.ipynb) on a free Colab GPU in about 25 minutes, and runs in the app with numpy (about 5 ms a judgement on an i5-11320H laptop).

**The designs we compared,** on 40,000 examples from later weeks for each quantity. Lower loss is better. "Ranks" is how often a wrong reading gets a higher chance of being wrong than a right one.

| Design | Numbers | Temperature: loss for the range / ranks | Humidity: loss for the range / ranks |
|---|---|---|---|
| Linear | 3,396 | 0.647 / 66% | 0.532 / 65% |
| Plain network | 117,188 | 0.494 / 84% | 0.417 / 83% |
| Small CNN | 5,216 | 0.566 / 78% | 0.470 / 78% |
| Large CNN, not told about the equipment | 41,732 | 0.454 / 86% | 0.380 / 85% |
| **Large CNN (used)** | 41,732 | **0.428 / 88%** | **0.354 / 87%** |

The best was chosen on weeks 13 to 15. The table shows the weeks after that. The fourth line shows what knowing about the equipment is worth.

**The check in places it had never seen:** two rooms that were left out of training, and a different building, an office.

| | Temperature, unseen rooms | Temperature, office | Humidity, unseen rooms | Humidity, office |
|---|---|---|---|---|
| The true value is in our range (aim: 90%) | 90% | 90% | 90% | 90% |
| The true value is in the datasheet's range | 85% | 85% | 83% | 84% |
| Quiet room, no fault: called "Not sure" | 0% | 1% | 0% | 0% |
| Regular waves, no fault: called "Not sure" | 0% | 1% | 0% | 0% |
| Sudden real change: called "Not sure" | 4% | 4% | 5% | 4% |
| Equipment ran, no fault: called "Not sure" | 2% | 2% | 2% | 2% |
| Reading really wrong: called "Not sure" | 48% | 46% | 47% | 44% |
| Reading really wrong: still called "Quite sure" | 24% | 27% | 24% | 27% |

**What it misses.** About one in four wrong readings still gets "Quite sure". By kind of fault, in unseen rooms, "Not sure" was said for 72 to 74% of the noisy sensors, 30 to 32% of the slow offsets, 22 to 28% of the sudden offsets and 29 to 30% of the stuck sensors. The `STUCK` flag finds more of those. One sensor alone cannot always tell a fault from a real change, and no network can fix that.

**What these numbers are not.** The rooms are real, but every sensor error and fault was added by software, and how often each happens was our choice. All training data is from one house. So this checks the training. It is not a KPI, not a result, and says nothing yet about our own DHT11.

**Three mistakes we made and fixed.** All showed when the network ran in the app, not in the tables above.

1. Faults began inside the history we had, but real changes began anywhere in two hours. So just after a start, the network took nearly every change for a fault. Now both begin at the same moments.
2. Rooms changed only once, and never had an air conditioner. So "it got hot, and then it was cooled" looked like a broken sensor, and Auto kept stopping. Now rooms change twice, equipment runs in almost half of them, and one in seven does not help although it runs.
3. The rooms never went up and down in small, regular waves, as with a thermostat. Our simulated rooms do. So after an hour the network called 54% of their good temperatures "Not sure". Now two homes in five have such waves in training, and in the same simulated rooms it is 0%.

Each time the examples became harder and the figures went down a little. The app got better.

For the third one we did not start again. We trained the network of the first table further, for 2,000 steps on a laptop, with the new examples (2026-12-29). `doubt.ipynb` has the new examples too, but has not been run from the start with them. The first table is from before.

**To train it again:** open `doubt.ipynb` in Colab, choose a T4 GPU and run all cells. It downloads the data by itself. Put `doubt.json` in `src/copilot/quality/` and `doubt_examples.json` in `tests/fixtures/`, then run the tests. They check that the app gives the same answers as the notebook.

| Data | Used for | Licence |
|---|---|---|
| [UCI Appliances Energy Prediction](https://archive.ics.uci.edu/dataset/374/appliances+energy+prediction) | Eight real rooms of one house | CC BY 4.0 |
| [UCI Occupancy Detection](https://archive.ics.uci.edu/dataset/357/occupancy+detection) | The office, for the check only | CC BY 4.0 |

## 2. The language model

We take an open base model, **Qwen3.5-0.8B** (Apache-2.0), and fine-tune it only for this copilot. It was not built from nothing by us, and we say so. What is ours is the task, the data and the checks.

**State:** trained on 2026-12-25 in Colab (free T4 GPU, a little over an hour) on 6,624 examples. The model file is not in the repository: ask the team for `copilot.gguf` (522 MB), or train it again.

The check on 120 questions about made-up homes it had never seen:

| | In Colab, full size | On a laptop, compressed (q4_k_m) |
|---|---|---|
| Answers in the right format | 100% | 100% |
| Statements the gate stopped | 0 | 0 |
| Wanted facts found | 98.3% | 97.3% |
| Time per answer | not measured | median 6.3 s, 95% within 31 s (i5-11320H, no graphics card) |

On one simulated session, none of the 36 texts in `eval/attacks.yaml` got a false statement onto the screen. We wrote both the attacks and the rules, so expect a stranger to do better.

**This shows that the training worked. It is not a KPI and not a result.** The homes were made up, the questions are in our own words, and our own gate did the checking. It says nothing about real rooms.

### What it learns

Each example is the exact prompt the running system would send, with the answer we want. It learns to use context: the room, the time of day, the question before, what the air conditioner is set to, what the person prefers and owns, and which sensors are not working. It also learns to say what cannot be known, and to ignore orders hidden in a question.

We wrote the answers with rules, and kept only those our gate shows word for word. So the model can become a fluent, short and local writer of answers we already trust. It cannot learn new facts about buildings from this. The gate still checks every sentence.

### Steps

1. **Make the data** (about 8 minutes on a laptop):

   ```powershell
   python -m training.build --rooms energydata_complete.csv --comfort comfort.csv --questions questions.txt
   ```

   Every option may be left out. Without the public files, rooms start from plausible ranges.
2. **Train:** open `training/finetune.ipynb` in Colab with a T4 GPU, upload `data/training/upload.zip`, run all cells.
3. **Check it** on homes it has never seen:

   ```powershell
   python -m training.check predictions.jsonl
   ```

   This is a check of the training, not a KPI. Do not rebuild the data between steps 1 and 3.
4. **Run it** with [llama.cpp](https://github.com/ggml-org/llama.cpp):

   ```powershell
   llama-server -m data/models/copilot.gguf --port 8081 -c 4096 --jinja --reasoning-budget 0
   ```

   If it closes at once on Windows, the Microsoft C++ runtime is too old. Install the [current one](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist), or put its DLLs beside `llama-server.exe`.

   Then set `COPILOT_PROVIDER=own,gemini` (or `own,local`) in `.env`. The first is asked first, and the next only when it fails. The built-in answers stay when all fail.
5. **Measure it** on recorded sessions from the kit: `python -m eval.run session1.csv session2.csv --provider own`. Only this gives results we may report.

### Data

| Data | Used for | Licence |
|---|---|---|
| [UCI Appliances Energy Prediction](https://archive.ics.uci.edu/dataset/374/appliances+energy+prediction), `energydata_complete.csv` | How real rooms warm, cool and get humid | CC BY 4.0 |
| [ASHRAE Global Thermal Comfort Database II](https://datadryad.org/stash/dataset/doi:10.6078/D1F671), measurements as CSV | When people really feel too hot or too cold | CC0 |

Both files were downloaded and read on 2026-12-25 (52,624 room stretches and 101,847 comfort votes). The second came from the authors' own [repository](https://github.com/CenterForTheBuiltEnvironment/ashrae-db-II), version 2.1.0, because the Dryad download needs an account. The builder stops with a clear message if the columns are not what it expects.

**What only the team can supply**, most useful first:

1. **200 to 300 real questions.** Ask family and friends what they would ask such a screen, in their own words and spelling. One per line, with `{room}` where a room name goes. Without them the model only knows our way of asking.
2. **Recordings from the real kit,** in several separate sessions. They are for testing, so never train on them.
3. **Ratings.** Two people who rate answers from 0 to 2, without knowing which system wrote them.

Nothing from `eval/questions.yaml` or `eval/attacks.yaml` is ever trained on. The builder leaves out close matches, and a test checks it.
