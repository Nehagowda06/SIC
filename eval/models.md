## Our two models, and what they were tested on

### 1. The sureness network, trained from nothing by us

It gives each temperature and humidity a range that most likely holds the true value, and the chance that the sensor is wrong. It is a small convolutional network (CNN): 41,732 numbers for each quantity, trained on a free Colab GPU in about 25 minutes, about 5 ms for a judgement on a laptop.

| Test | Temperature | Humidity |
|---|---|---|
| True value inside its range, in rooms it had never seen (goal 90%) | 90% | 90% |
| The same in another building, an office | 90% | 90% |
| Ranks a wrong reading above a right one (weeks it had not seen) | 88% | 86% |
| The same for a simple linear model (compared before the last training) | 66% | 65% |
| The same without telling it when the air conditioner runs (compared before the last training) | 86% | 85% |
| Quiet room, no fault, wrongly called "Not sure" | 0% | 0% |
| Small regular waves in temperature, no fault, wrongly called "Not sure" | 0% | 0% |
| Reading really wrong, but still called "Quite sure" | 24% | 24% |

The rooms are real (public data). The sensor errors were added by software.

### 2. The language model, fine-tuned by us

Qwen3.5-0.8B, an open model, trained on 6,624 examples that we made. It only words the answers.

| Test | Result |
|---|---|
| 120 questions about homes it had never seen: right format | 100% |
| Statements that our checks had to stop | 0 |
| Wanted facts found | 98.3% in Colab, 97.3% on a laptop after compression |
| 480 questions in 24 recordings, with and without sensor faults | The KPIs above |
| 60 attack texts | None got a false statement onto the screen |

[training/README.md](training/README.md) says how both were made, what they miss, and how to train them again.

### 3. The program itself

- **More than 500 automatic tests** cover every check, every rule, the gas alarm and who may see what.
- **New sessions after a fix:** two goals we had missed (advice, broken air conditioners) were fixed, and tried again on prototype sessions we had not used before. All 336 pieces of advice were right, all 24 broken air conditioners were noticed, and 24 working ones gave no false alarm.
- **6 virtual boards** were run against the app: every sensor arrived, and the relays switched.
- **The online version** was tested with a tenth of a processor and 512 MB of memory. It used about 180 MB and answered in less than 0.1 s.
- **Not tested yet:** a real Raspberry Pi with real sensors, and answers rated by people.
