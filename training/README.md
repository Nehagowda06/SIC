# Our own model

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

## What it learns

Each example is the exact prompt the running system would send, with the answer we want. It learns to use context: the room, the time of day, the question before, what the air conditioner is set to, what the person prefers and owns, and which sensors are not working. It also learns to say what cannot be known, and to ignore orders hidden in a question.

We wrote the answers with rules, and kept only those our gate shows word for word. So the model can become a fluent, short and local writer of answers we already trust. It cannot learn new facts about buildings from this. The gate still checks every sentence.

## Steps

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

## Data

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
