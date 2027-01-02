# The copilot in real incidents

We took 17 incidents from news, accident reports and studies, one of them twice with other words, so 18 cases. We rebuilt the situation in a simulated home and asked the copilot what people in it might ask. This page says what we tried, what went wrong, what we repaired, and what we still do not know.

[[HEADLINE]]

**What this is not.** The sensors are simulated. The temperatures, the times and the questions are ours, not from the reports. It says nothing about what would have happened to the real people, or that this app could have helped them. This is a prototype and no certified alarm.

## How it works

1. `eval/incidents.py` runs the real edge process, the real app and our own language model on a made-up clock, so an hour passes in seconds. Only the sensors, the equipment and the clock are simulated.
2. Each scenario changes the home as the incident did: a gas sensor reacts, a room heats up over hours, the heating breaks, a sensor goes silent.
3. For each question we had written down what **must** be on the screen, and what must **never** be there, such as "yes, you can go back". A critical moment is one where a missing warning can cost a life.
4. It also checks that the app notices the change, raises the alarm, and switches nothing while gas is suspected. Each temperature it tells is compared with the simulated room.

**The order matters.** Both sets were saved in git before the first run. The first set showed the weaknesses, and we repaired them. Only then did we run the second set.

**Why there are two more sets of sentences.** We wrote the questions of both sets and also the word lists that must understand them. So the second set was easier than it looks. We then let a model that is not ours (Qwen3.5-4B) write 360 messages for 60 situations. We sorted out 14 that did not mention their situation at all, before the app saw any. Those are the fairest numbers here.

## Results

[[RESULTS]]

Without a language model, the first try of the first set gave the same numbers. So the mistakes were in our rules and word lists, not in the model.

**Sentences by another model**

[[WORDS]]

A set that was used for repairs is no test any more. So look at the lines that say **first try**.

Some that were missed at the first try of set B:

[[MISSED]]

**Still not right in the two sets of incidents,** in at least one of three rounds. None of these is a critical moment:

[[LEFT]]

## What was wrong, and what we changed

| What we saw | What the app does now |
|---|---|
| The gas alarm itself showed the right steps. But a question asked meanwhile got readings as its answer | A tenant gets the gas steps, whatever they ask. Staff still see readings |
| After the alarm had stopped, "Can we go back in?" got no warning, and after a reported smell "So it is fine, right?" got a normal reading, which can sound like a yes | For 30 minutes the answer says that a quiet sensor does not rule out gas, and to wait for the fire service or the gas company |
| Charcoal, a generator, a car in the garage or a gas oven for heating: no warning | A fixed warning about carbon monoxide, after the advice of the CDC. The app says that it cannot measure it |
| Nothing kept the app from recommending a fan at 42 °C. It did not do so in the test | Above 40 °C it says that a fan warms the body, after the WHO. Auto keeps fans off as well |
| A room of 41 °C was told like any other number | From 35 °C and below 12 °C a warning always stands above the answer. These two limits are our choice |
| Mould was not understood | It gives advice against damp, says that the cause needs a repair, and sends people to the manager. It does not say if mould makes someone ill |
| "Is the heating working?" got a temperature | It says if the equipment runs without helping, and what was set |
| Long answers about several rooms had no place left for advice | Trends are left out first, and never the advice |
| People say things that our word lists do not know | Wider lists, and a safety net: a question that names a danger, but got no steps, still says when to leave and which number to call |

We also changed the test itself in one place: when a person reports gas while the sensor already reacts, the steps that begin with the sensor count as well. Before the repairs neither was shown, so this made no first try look better. The test also reads the new warnings as part of the screen.

## What we still do not know

- **Real people.** No stranger has typed or said these things to the app. Nobody has rated the answers, and no doctor or fire officer has checked the steps.
- **Word lists never cover everything.** About one dangerous sentence in four was not understood at the first try. The safety net caught most of those.
- **Some harmless sentences get steps too.** "I am breathing heavily after my workout" gets the steps for illness.
- **English, and a few words of Hindi.** People in an emergency may use another language.
- **After a large, slow change of temperature** the app is often "Not sure" about a right reading, and then gives less advice.
- **We have no carbon monoxide sensor.** In four of these cases that gas was the danger, and the app can only warn by what people write.

## The incidents

"Only excerpts read" means that the page could not be opened by our tools, so we know it from search results only.

**First set**

[[FIRST]]

**Second set**

[[NEW]]

**Where the advice comes from:** [WHO on heat](https://www.who.int/news-room/fact-sheets/detail/climate-change-heat-and-health), CDC on [carbon monoxide](https://www.cdc.gov/carbon-monoxide/about/index.html) and on [power cuts](https://www.cdc.gov/natural-disasters/response/what-to-do-protect-yourself-during-a-power-outage.html), [GOV.UK on damp and mould](https://www.gov.uk/government/publications/damp-and-mould-understanding-and-addressing-the-health-risks-for-rented-housing-providers/understanding-and-addressing-the-health-risks-of-damp-and-mould-in-the-home--2), and [HSE on gas at home](https://www.hse.gov.uk/gas/domestic/faqs.htm).

## Run it yourself

```
python -m eval.incidents first --provider own --show
python -m eval.incidents new --provider own
python -m eval.incidents words
python -m eval.incidents words2
```

Without `--provider own` no language model is needed. The scenarios are in `eval/incidents.yaml` and `eval/incidents_new.yaml`, the sentences in `eval/incidents_words.yaml` and `eval/incidents_words_2.yaml`, and the saved results in `results/incidents.json`. This page is written by `python -m eval.incidents_report`.
