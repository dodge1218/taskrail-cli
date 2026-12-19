# TaskRail benchmark

A small, reproducible harness for one question: **does running the same agent inside a TaskRail rail change token use,
cache-read tokens, cost, latency or task success compared with running it natively?**

**No results are published here.** The repository ships the harness, three tasks and their checks, and a synthetic
self-test that proves the plumbing. Any number you see in a self-test report is fabricated by a stand-in agent and is
stamped `SYNTHETIC`. A result exists only after a real run of both arms, with the raw `results.jsonl` kept next to it.

## What is compared

| | native arm | TaskRail arm |
|---|---|---|
| agent + model | the agent command you give | **the same command** |
| around it | nothing | `taskrail init/new/context/run/proof`: spec, bounded context manifest, token budget, stop condition, acceptance check |

Because the inner agent is identical, the only variable is the rail. Anything else (different models, different effort,
different prompts per arm) invalidates the comparison.

## Measured per run

- **task success**: exit code of `tasks/<name>/check.py`, run by the harness after the agent finishes. The agent's own
  exit code and its own claims are recorded but never used for success. Checks live outside the fixture the agent can edit.
- **tokens**: input, cache-read (`cached`), output and total, as the agent reports them in `$TASKRAIL_USAGE_FILE`
  (`taskrail-usage-wrap` produces this for Claude Code and Codex). A run with no usage file is counted as *missing*, shown
  in the table, and excluded from sums. It is never treated as zero.
- **cost**: list price x provider-reported tokens, only if the arm declares `prices_usd_per_1m`; otherwise `n/a`
  (subscriptions have no per-call price). This is a derived figure, not an invoice.
- **latency**: wall-clock for the whole arm, including the rail's own setup (the TaskRail arm pays for `init/new/context/proof`).

## Run it

```bash
# 1. prove the harness and tasks are sound (no model, no spend; numbers are synthetic)
python bench/run_bench.py --arms bench/arms.selftest.json --runs 2 --out /tmp/bench-selftest
python -m unittest tests.test_bench

# 2. a real run: copy bench/arms.example.json, set the real agent command and prices, try ONE task once by hand, then
python bench/run_bench.py --arms my-arms.json --runs 10 --out bench/results/2026-01-01-claude --seed 0
```

A real run spends the agent's quota or money, so decide the budget before starting. Arms are interleaved in a seeded random
order so drift (load, rate limits, time of day) does not land on one arm. The harness refuses to overwrite an existing results dir.

## Limits you should state when you report a result

- Three small toy tasks measure plumbing and gross differences only. They say nothing about large repositories, long
  sessions or hard tasks, which is where a rail is supposed to matter. Add tasks in `bench/tasks/<name>/{task.md,fixture/,solution/,check.py}`;
  `tests/test_bench.py` verifies every task fails as shipped and passes with its reference solution.
- Fewer than ~20 runs per arm cannot support a claim about a difference. The report says so when you are below that.
- Cache-read tokens depend on provider cache behaviour and timing, so they vary run to run even for identical inputs.
- Report the model, effort, agent version, date and the raw `results.jsonl`.
