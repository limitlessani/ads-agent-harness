# ads-agent-harness

A harness where an AI agent runs ads for three made-up brands, and a simulated market to test it in.

I have run ads for online brands for years, and the hard part is that you can't tell if a decision was good or just lucky. You can't run the same week twice with a real store. In a simulated market you can, so I built one along with the harness. The brands and all the numbers are invented, and any resemblance to a real business is a coincidence.

## What the agent does in a normal week

This is from the saved runs. The brand sells tea and snacks (`runs/trial32/memory.json`).

**Week 3.** The agent wasn't sure that generic search ads were bringing new buyers, so it paused them for a week to find out.

**Week 4.** "Pausing generic search cost real sales. Orders from outside Meta fell from 334 to 257, a drop of 77 against the 72 orders it had been credited with, so we are switching it back on at the same budget."

**Week 5.** "Orders outside Meta rose by 108 when generic search came back, so that search spend looks worthwhile."

It did the same test on brand search ads, saw almost no change, and left them off. Both results went into its notes, and it used them in the weeks after.

## Results

I tested it in 8 markets, with the same 3 brands in each. They are new random versions of the simulated market that I had not used while building the agent.

| | Profit added, ₹ lakh | Harness ahead |
|---|---|---|
| A buyer who can see how the market really works, planning a week at a time | 488.8 | |
| **The harness** | **253.3** | |
| Strongest simple rule: test ads for three weeks, then keep relaunching the best kind | 170.2 | 21 of 24 |
| Move budget by profit | 63.2 | 24 of 24 |
| Move budget by ROAS | 36.2 | 24 of 24 |
| Cut spending every week | -0.4 | 24 of 24 |
| Change nothing | -122.1 | 24 of 24 |

My first four rules were too easy to beat. A reviewer pointed it out and wrote the stronger one, after reading the simulator's code. Its settings were picked on markets 1 to 5, which are not in this table.

- **Most of what the agent missed came from choosing ads.** Budgets matter much less until the ads are right. So that is where I would work next.
- **Remembering past weeks helped** for 13 of 15 brands, in the 5 markets where I ran it with and without memory.

I also tried three changes to make it better, and dropped all three:

| Change | What happened |
|---|---|
| A results table by ad format, and more testing early on | Made less on the practice market (₹22.4 lakh against ₹33.4 lakh) |
| A full record of everything tried, and questioning its own beliefs every few weeks | Fixed the one brand I made it for, but did worse for the other five |
| Remembering only the facts about ads, not its conclusions | A tie, so I kept the simpler version |

The code for each is in [`docs/`](docs), with the plans for the memory tests.

## How to read these numbers

- The agent ran once in each market, so this is 8 markets and not 24 separate ones.
- I wrote both the market and the agent's instructions. The instructions explain how ads generally behave, such as ads wearing out. The agent never sees the market's hidden values.
- It shows how the agent does in this simulation. It doesn't show what it would earn for a real brand.

## How it works

Every week, for 12 weeks:

1. The harness reads each brand's ads, orders and deliveries, the way the real platforms would report them.
2. Plain code works out the profit after returns. The model never does the maths.
3. The agent decides on budgets and new ads, using its notes from earlier weeks.
4. Fixed limits check every change. The model can't override them.
5. The market moves by a week, and the agent writes down what it learned.

| Folder | What is in it |
|---|---|
| `world/` | The market, and lookalikes of the Meta, Google, Shopify and courier connections |
| `harness/` | The agent, its memory, the profit maths, the limits and the simple rules |
| `harness/full/` | A longer version with approvals, undo, an emergency stop and nine planted faults, such as a crash halfway or a change that didn't save |
| `runs/` | The saved decisions behind the results above |

## Run it

It needs Python 3 and nothing else to install. These are free and don't call a model:

```sh
python3 -m harness.gap                  # the results table, from the saved runs
python3 -m harness.verdict              # with and without memory
python3 -m harness.baselines 1 2 3      # only the simple rules
python3 -m unittest tests.test_core tests.test_full
```

To run the agent yourself you need Claude Code, signed in. It uses your plan, and `--cap` sets the most it can spend for each version, in dollars at API prices:

```sh
python3 run.py --seed 99 --name mine --cap 7
```

## License

Free for non-commercial use, under the [PolyForm Noncommercial License](LICENSE). Individuals can use it for personal projects, study and research, and so can charities, schools and public organizations. For commercial use, please ask me first.
