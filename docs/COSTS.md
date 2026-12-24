# What TaskRail costs, and when it saves

Measured on 23 December 2026 with small synthetic tasks and hidden checks. Dollars are list prices times the usage the provider reported, not invoices.
Raw rows and scripts that rebuild every table without a model: `bench/openclaw_arms/`, `bench/claude_code/`, `bench/exp2/`, `examples/lanes/RESULTS.md`.

## In OpenClaw, against OpenClaw alone

Six task types that were not used for tuning, three repetitions each: 18 runs per column. The first three columns use one model (gpt-6.2-sol) for chat and worker; the last one gives the worker a small model (gpt-6-luna).

| 18 runs each | OpenClaw alone | TaskRail before | TaskRail now | TaskRail now, small worker model |
|---|---:|---:|---:|---:|
| Passed the hidden check | 14 | 15 | 15 | 14 |
| Quality, 0 to 1 | 0.86 | 0.89 | 0.92 | 0.81 |
| Said "done", hidden check failed | 4 | 3 | 2 | 3 |
| Model calls | 263 | 423 | 281 | 251 |
| Tokens, cache reads included | 4.45 M | 7.17 M | 4.83 M | 5.19 M |
| Cost | $2.01 | $2.89 | $1.98 | $0.52 |
| Cost per success | $0.144 | $0.193 | $0.132 | $0.037 |
| Median time | 69 s | 107 s | 76 s | 79 s |

What this shows, and what it does not:

- **With the same model TaskRail does not save money.** The total is equal (ratio 0.98, 95% interval 0.69 to 1.76), and only because OpenClaw alone spent much on one task that asks for two workers. On the other five tasks TaskRail cost **1.5 times** as much. You pay for the limits, the permission and an independent check.
- **With a small worker model it cost 74% less** than OpenClaw alone with the strong model (interval 45% to 85%), with as many successes (14 and 14) but more tokens (+17%). Quality was a little lower, within chance; in the smaller tuning set it passed 4 of 6 against 6 of 6. Use it where a good check exists: `taskrail setup-openclaw --worker-model provider/model`.
- The small model without TaskRail was cheaper still ($0.18) but passed only 10 of 18, and said "done" in all 8 failed runs.
- The one-call tool made TaskRail 32% cheaper than our previous version (interval 21% to 39%) with the same successes.
- No arm passed the two-worker task reliably: its hidden check asks for a value the project never states. It is counted as failed for everyone.
- 18 runs of 6 tasks are few. The intervals are drawn over tasks and hold for these tasks only.
- In one of the 18 runs of "TaskRail now" the worker woke up again after the check and used 140,656 tokens that TaskRail itself did not count. The table includes them. Since then TaskRail closes the worker's session after every run: about 4 seconds more, no model call. The table was not measured again with that change.

## Which way of working costs what

| You want | Use | Measured |
|---|---|---|
| A small job with a clear check, cheap | `taskrail-router --task TASK.md --root REPO --accept-cmd "..." --escalate-tier mid`, no chat | 40% lower cost and 62% fewer tokens than Claude Code with the same cheap model (40 pairs of runs, 10 tasks); 39 of 40 passed the hidden check, against 35 of 40. The escalation never had to run |
| A strong chat hands a small job to a cheaper worker | works, but **costs more**: 69% more than the strong chat doing it alone (20 pairs) | choose it for limits, permission and an independent check, not to save |
| A long project with many independent steps | `--mode bounded` | 72% fewer tokens, 38% lower cost per run, 28% lower per success, 3.2 times the calls, twice the time (60 pairs, 6 tasks). Passed 43 of 60 against 50 of 60: **do not use it when a later step needs an earlier decision**, and check the result against the whole request |
| Several work packages at once | lanes (`examples/lanes`) | 4.3 times the cost of native subagents for about twice the verified issues (3 runs each, one fixture). `LN_PROTOCOL=lean`: 11% fewer tokens than the previous flow |

## What costs nothing

Checks are programs: running one uses no tokens. So does every permission, limit and receipt. What costs is each extra turn of a model around the work, above all of the chat.

- Use the one-call tool `taskrail_do` instead of the single steps.
- Keep the chat short: every turn sends the whole chat again, at best at the cache price.
- A review by a model of work that already passed its check did not rescue a single run in our older test and cost 169% more per success. Supervision by a model stays off unless you ask for it.
- One targeted correction with the check's reasons is on by default (`corrections`, 0 to 3).

These are results for these tasks, models and prices. Measure your own work with `taskrail-bench` before relying on a percentage.
