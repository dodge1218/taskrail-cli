# Scoreboard: what TaskRail saves, and what it costs

Measured 18 to 23 December 2026 on small, made-up coding tasks. Dollars are **list prices times the usage the provider reported**, not invoices.
Each row is its own test. Do not add rows together or average them.

## All results

| Way of working | Compared with | Passed the hidden check | Cost | Tokens |
|---|---|---:|---:|---:|
| **Router, no chat**, claude-haiku-5-5 | Claude Code, same model | 39 of 40 vs 35 of 40 | **40% less** | 62% fewer |
| **OpenClaw + TaskRail, small worker model** | OpenClaw alone, strong model | 14 of 18 vs 14 of 18 | **74% less** | 17% **more** |
| **OpenClaw + TaskRail, same model** | OpenClaw alone | 15 of 18 vs 14 of 18 | 1.8% less, no clear difference | 9% more |
| **Small steps** (`--mode bounded`) | one long session, same model | 43 of 60 vs 50 of 60 | 38% less | 72% fewer |
| **Strong Claude Code chat hands a job to a small worker** | the same chat alone | 19 of 20 vs 20 of 20 | **69% more** | 3.5 times |
| **Six parallel work packages** (lanes) | OpenClaw alone, same model | 15 vs 7 of 17 issues (median) | **4.3 times** | 4.6 times |

**In one sentence:** TaskRail saves money when it lets a cheaper way of working do the job and a program checks the result. It does not make the same model cheaper inside a chat.

## The four rows in the README

The README shows totals over all runs of a row. The rows have different numbers of runs, so their dollars cannot be compared with each other. All four were measured on 23 December 2026.

| README row | Models without TaskRail | Models with TaskRail | Runs per side | Total cost | Mean per run | Passed |
|---|---|---|---:|---:|---:|---:|
| OpenClaw, small worker model | gpt-6.2-sol for everything | chat gpt-6.2-sol, worker gpt-6-luna | 18 | $2.013 → $0.521 | $0.1118 → $0.0289 | 14 → 14 |
| TaskRail's router vs Claude Code, same model | claude-haiku-5-5 | router with claude-haiku-5-5, no chat; claude-sonnet-5-6 as fallback, never called | 40 | $0.246 → $0.148 | $0.0062 → $0.0037 | 35 → 39 |
| OpenClaw, same model | gpt-6.2-sol for everything | gpt-6.2-sol for everything | 18 | $2.013 → $1.976 | $0.1118 → $0.1098 | 14 → 15 |
| Claude Code, delegating small tasks | claude-sonnet-5-6 | chat claude-sonnet-5-6, worker claude-haiku-5-5 | 20 | $1.289 → $2.180 | $0.0645 → $0.1090 | 20 → 19 |

- **Quality:** a score from 0 to 1 for how much of the hidden check passed. OpenClaw alone 0.86, TaskRail with the same model 0.92, with the small worker 0.81.
- **Reasoning effort:** medium in both OpenClaw rows and in the router. For Claude Code it was not set and not recorded.
- **Rates:** in the [README](../README.md#how-much-can-taskrail-save-you), under "Rates used". The web page they came from and the day they were copied were not recorded.
- **Left out:** three Claude Code runs were cut off by an outage and repeated. Their calls cost $0.09. They are not in the totals and not in the published files.

## Cost per success, time and people

| Test | Cost per success, TaskRail vs other | Median time per run | People stepping in during a run |
|---|---:|---:|---:|
| Router vs Claude Code | $0.0038 vs $0.0070 | 25 s vs 29 s | scripted, none |
| OpenClaw, small worker vs strong model alone | $0.037 vs $0.144 | 79 s vs 69 s | 0 vs 0 |
| OpenClaw, same model | $0.132 vs $0.144 | 76 s vs 69 s | 0 vs 0 |
| Small steps vs long session | $0.0164 vs $0.0227 | 55 s vs 28 s | scripted, none |
| Strong chat hands over vs alone | $0.115 vs $0.064 | 59 s vs 19 s | scripted, none |
| Lanes vs OpenClaw alone | not given: runs are not pass or fail | 264 s vs 279 s | 0 vs 0 |

## How sure is this?

All runs in the table are MEASURED. Ranges are 95% intervals. They are drawn over whole tasks, so they hold for these tasks only.

| Test | Size | Range for the cost | What weakens it |
|---|---|---|---|
| Router | 40 pairs, 10 tasks | 32% to 48% less | 20 pairs ran side by side in mixed order (45% less). The other 20 ran about 20 minutes apart (35% less). On the five tasks not used for tuning: 36% less. Three of the four extra successes come from one task. In those other 20 pairs and their Claude Code runs, a folder with solutions was readable; a search of all transcripts found no access. |
| OpenClaw, small worker | 18 pairs, 6 tasks | 45% to 85% less | More than half of the cost of OpenClaw alone came from one two-worker task that it never passed. **Without that task: 55% less** (36% to 64%) with 35% more tokens, 13 vs 14 of 15 passed. In the tuning tasks the small worker passed 4 of 6, OpenClaw alone 6 of 6. |
| OpenClaw, same model | 18 pairs, 6 tasks | 31% less to 76% more | Without the two-worker task TaskRail costs **51% more**. |
| Small steps | 60 pairs, 6 tasks | 31% to 44% less | One task passed 0 of 10 with small steps and 10 of 10 without. We had set a limit of 5 points fewer successes before the test. It missed that limit, so it is not the default. |
| Handing over from a chat | 20 pairs, 10 tasks | 36% to 126% more | Small jobs only; reasoning effort was not recorded |
| Lanes | 3 runs each, one project | none, too few runs | Descriptive only. This is the shorter flow, `LN_PROTOCOL=lean`; it is not the default. The default flow cost 4.6 times as much as OpenClaw alone (2 runs). |

Two more things to know about the OpenClaw rows:

- **The small model alone was cheaper still.** OpenClaw with the small model for everything cost $0.18, against $0.52 with TaskRail. Its cost per success was lower too ($0.018 vs $0.037). But it passed only 10 of 18, and said "done" in all 8 failed runs. With TaskRail and the small worker that happened in 3 runs.
- **The cache can flatter a result.** If the first call of every session gets no cache reads, the 74% becomes 66%. With the same model, 1.8% less becomes 4.6% more.

## Where every saved dollar and token came from

| Source | What happens | Effect |
|---|---|---|
| A cheaper model does the work, a program checks it | Against OpenClaw alone the chat fell from $1.13 to $0.39 and the workers from $0.88 to $0.13. Against TaskRail with the same model only the worker cost fell, from $1.59 to $0.13 | all of the saving in the OpenClaw test. No tokens saved: at gpt-6.2-sol rates the same tokens would cost $2.65, 32% more than OpenClaw alone (MODELED) |
| No chat around a small job | The router sends less text with each job than a full chat program | 40% less cost, 62% fewer tokens. The saving belongs to the whole: loop, prompt, tools and limits differ too. The switch to a stronger model never had to run |
| One call instead of many single steps | The chat takes fewer turns: 77 calls instead of 214 | 32% cheaper than **our own previous version** (21% to 39%), not than OpenClaw |
| Small steps with little context | Each step starts fresh and does not carry the whole history | 72% fewer tokens but only 38% less cost |
| Checks by program | Tests and file checks run without a model | no tokens |
| One targeted correction | The worker gets only the reasons of the failed check | on by default. Its saving was not measured alone |

**Why fewer tokens is not the same as less money.** In the small-steps test most tokens of the long session were cache reads, the cheapest kind. Small steps remove many of those, but need new cache entries and more output, which cost more. So 72% fewer tokens became 38% less cost. In the OpenClaw test it went the other way: 17% more tokens, 74% less cost.

## What costs extra

- **Every extra turn of a strong chat.** This is the main overhead. It is why handing over a small job cost 69% more.
- **Every new session** starts with a prompt that is often not in the cache yet.
- **A second model that reviews.** See the next section.
- **More steps mean more calls:** 3.2 times as many with small steps, and twice the time.

All of this is inside the numbers above: chat, worker, corrections and TaskRail's own extra turns. Not inside: building TaskRail, building the tests, and running the hidden checks, which use no model.

## Results that went against us

- **Supervision by a stronger model raised the cost per success by 169%** ($0.0081 to $0.0217; 45 runs each, 37 vs 36 passed). No failing run was rescued. Three of the nine tasks had flawed instructions. Without them it still cost 55% more per success. It is off by default.
- **The first OpenClaw comparison used 1.96 times the tokens** (775,454 vs 395,627, one run each). TaskRail proved 9 of 17 planted issues, OpenClaw alone 5, after one human follow-up. The cost per proven issue was 1.76 times as high (MODELED prices). About 169,000 of the tokens were compiled files that our own test setup had left in the folder. Without them it would be about 1.53 times (MODELED). The recorded result stays 1.96.
- **On a small five-part maintenance job plain OpenClaw was cheapest:** TaskRail used 45% more tokens per finished job (3 runs each, all passed).
- **Our previous OpenClaw version cost 43% more** than OpenClaw alone.
- **No version passed the two-worker task reliably.** Its hidden check wants a value the project never states. OpenClaw alone never passed it; the small-worker version passed it once in three.
- Seven OpenClaw runs of the main test failed for technical reasons. They are in the published rows, outside the comparison, and were repeated.
- The final OpenClaw code closes the worker's session before the check (about 4 seconds, no model call). The table was not measured again with that change.

## What the words mean

| Word | Meaning here |
|---|---|
| Billed dollars | What a provider really charged. **We do not report any.** No result here was compared with an invoice |
| API-equivalent dollars | List price times reported usage. This is every dollar figure on this page |
| Subscription use | The first OpenClaw comparison and the maintenance job ran on a subscription. Extra cash: $0. Their dollar figures are MODELED. The other figures come from usage records of API calls |
| Fresh input | New text the model reads at full price |
| Cached input | Text the provider already had. Much cheaper, but it still counts as a token |
| Cache creation | Text stored for later calls. Costs more than fresh input with these models |
| Output | What the model writes, its reasoning included. The dearest kind |
| Total tokens | All four added, each counted once |
| Passed | A hidden check passed. The worker never sees it. The model's own "done" does not count |

The OpenClaw test, split (18 runs each):

| Kind of token | OpenClaw alone | TaskRail, same model | TaskRail, small worker |
|---|---:|---:|---:|
| Fresh input | 789 | 843 | 753 |
| Cached input | 3,992,435 | 4,399,714 | 4,621,539 |
| Cache creation | 390,195 | 363,112 | 464,707 |
| Output | 63,654 | 62,678 | 102,283 |
| **Total tokens** | **4,447,073** | **4,826,347** | **5,189,282** |
| **Cost** | **$2.01** | **$1.98** | **$0.52** |

## Counting errors we found and fixed

- **Follow-up turns were missed.** In one recorded session TaskRail booked 66,972 tokens. The provider's record says 215,116. The second and third turn (103,240 and 44,904) had been booked as zero. The fixed code gives 215,116, also when the record is read again.
- **Cache writes were counted twice** in the supervision test: 67,001,204 tokens became 58,521,749. The dollars did not change ($2.58).

These are corrections of our counting. They are not savings.

## Older numbers you may have seen

- **"73.5% fewer tokens"**: right for the first small-steps test (60 pairs, version 0.1). Its cost fell by 39%, and 44 vs 46 of 60 passed. The repeat on newer code gave 72% and 38%, with fewer successes. Use the repeat.
- **"43% lower cost"**: from 11 pairs with another model. 26 of the 48 started runs were left out, 24 of them because no usage was recorded. We no longer use it.

## Raw data, and how to repeat it

These commands need no model and no account. Run them from the repository folder.

| Test | Raw data and rules | Rebuild the table |
|---|---|---|
| OpenClaw, all versions | [rows](../bench/openclaw_arms/results/runs.jsonl), [rules](../bench/openclaw_arms/PREREG.md) | `python bench/openclaw_arms/report.py board bench/openclaw_arms/results/runs.jsonl --split heldout --arms A,B,C,D,E --batch h10,y2,y3` |
| the same without the two-worker task | same | add `--skip two_ledger` |
| Router and Claude Code | [folder](../bench/claude_code/) | `python bench/claude_code/report.py bench/claude_code/results/cc3_rows.jsonl bench/claude_code/results/cc3_calls.jsonl`, then the same with `cc1_cc2_rows.jsonl` and `cc1_cc2_calls.jsonl`. The 40 pairs are both tables added |
| Small steps, repeat | [rows](../bench/exp2/repeat_20261223.jsonl), [notes](../bench/exp2/REPEAT_20261223.md) | `python bench/exp2/pool_repeat.py` |
| Small steps, first test | [folder](../bench/results/2026-12-19-exp2/) | table in [benchmarks/RESULTS.md](../benchmarks/RESULTS.md) |
| Supervision | [folder](../bench/results/2026-12-21-exp4/) | table in [benchmarks/RESULTS.md](../benchmarks/RESULTS.md) |
| Lanes, first comparison | [runs](../examples/lanes/runs/), [results](../examples/lanes/RESULTS.md) | `python3 harness/replay.py` in `examples/lanes` (Linux or macOS) |
| Lanes, 23 December | [table of every run](../examples/lanes/RESULTS.md) | the raw rows are not in this repository |
| Maintenance job | [folder](../examples/finops_bench/) | `python examples/finops_bench/harness/replay.py` |

To run a test again with real models, follow [bench/openclaw_arms/README.md](../bench/openclaw_arms/README.md) or [bench/claude_code/README.md](../bench/claude_code/README.md). That costs money.
The ranges can differ by a point between scripts, because they are drawn at random. The sums do not. The commands print the two router batches apart; the range for all 40 pairs comes from our own script over the same rows.

These are few tasks, few models and one set of prices. Measure your own work before you rely on a percentage. Advice on which way to choose: [COSTS.md](COSTS.md).
