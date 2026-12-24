# Three arms on OpenClaw 2026.12.16: rules, fixed before the comparison

- **A native**: OpenClaw agent, no TaskRail installed or connected. **B previous TaskRail**: the Stage 3 final commit. **C optimized TaskRail**: a later commit, given as an argument.
- Same in all arms: model, reasoning setting, tools, permissions, project copy, task text, check command, sandbox, time limit. B and C get `/taskrail ` in front of the text and `taskrail setup-openclaw --project P --check CMD --yes`
  before the run (as docs/OPENCLAW.md says). Nobody types during a run.
- Six kinds of task (simple, several files, documentation needed, data transformation, a rule that only the check reveals, two independent parts for two workers), one tuning task and one held-out task each.
  Held-out tasks are run only once the code of arm C is fixed. Nobody tunes on them or reads their transcripts before. The two project families with rules in their documentation do not overlap between tuning and held out.
- The visible check is weaker than the hidden check. Hidden checks are never inside the sandbox and run after the agent has ended.
- Success = the hidden check passes. For the two-worker tasks both parts must pass; the share that passes is also given as `quality`.
- Change before the held-out runs: the first two-worker tasks were security-research lanes. The provider's cybersecurity policy refused them for the main model in the tuning batch (all four arms that use it). They were replaced by ordinary feature work in two
  separate code bases, for tuning and held out alike. The refused runs stay in the raw data and are reported apart. The held-out security task was never run with a model.
- Second question, reported apart: **D** = C with a small worker model, **E** = native OpenClaw with the small model for everything. Every call is priced by its own model.
- Every run is a row, failed starts too. Infrastructure errors are marked and shown, not removed. No run is repeated under the same name.
- Order: blocks of one task and repetition, arms in random order inside a block, blocks in random order, fixed seed.
- Cost: list prices times the usage that the provider reported, taken from every request (chat, worker, subagent). Also given: the cost without cache reads that a run's first call got from an earlier run.
- Comparison: paired by task and repetition; mean differences and cost ratios with 95% bootstrap intervals. If an interval includes "no difference", that is what the report says.
- Isolation: the sandbox shows no repository copy, no hidden check and no other home folder; the visible check is mounted read-only. OpenClaw's first-run ritual (naming the assistant) is closed in every arm.
- A run ends when no session has made a model call for a while, not when the chat command returns.
- Only complete blocks (every arm present) enter the comparison; incomplete ones are listed. A call without a usage report makes a total "at least".
- Intervals: bootstrap by task, repetitions of a task together. Six tasks: the result holds for these tasks. An interval that includes zero is not shown as "equal quality".
- The second cost figure is a sensitivity figure: cache reads in the first call of every session are priced as cache writes.
- "Held out" means: not used to tune arm C. Tasks from earlier experiments of this repository: `kv`, `rename`, `slug` (bench/tasks), `percent`, `average`, `two_conf` (exp4), `stack` (exp2), `latefee`, `two_ledger` (exp3), `release` (finops_bench). New: `stock`, `hours`.

## After the freeze (2026-12-23)

- Held-out batches: `h10` (repetition 1 of all tasks, repetition 2 of all but `stack`), `y3` (`stack`, repetition 2), `y2` (repetition 3). Two machines, each block whole on one. The distribution was changed twice during the runs, for speed; pass/fail lines of earlier runs had been seen, totals had not.
- `h10b` (one run, stopped: memory full with four at once) and `y1` (six runs: no connection to the relay) are infrastructure failures. They are kept in `results/runs.jsonl`, outside the comparison, and were repeated under new names.
- `report.py` changed after the freeze: last words of the chat are read from the transcript, tasks can be left out by option, `--skip lanes36` in the tuning board. Pass/fail, tokens and dollars are not affected.
- `two_ledger`: the frozen hidden check wants the currency value USD, which the project does not state. The frozen result is the main one. `posthoc_workers.py` judges the same files again with USD or EUR accepted (`results/posthoc_workers.json`); this was decided after the results were seen.
- `h10_C_stack_r1`: the worker ended its turn to wait for a background command, TaskRail closed the run and accepted the check, then the worker woke up and made 5 more calls (140,656 tokens, not in TaskRail's count) and changed files. The hidden check saw the later state, because the harness waits until a run is idle.
