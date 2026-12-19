# Pilot preregistration (frozen before any measured run)

Date frozen: 2026-12-18. Frozen artifacts are hashed into `freeze.json` by `bench/pilot_guarded.py` at launch, from a clean git tree.
This pilot validates INSTRUMENTATION. It is not evidence that guarded execution works in general.

## Question
Does the guarded execution layer (taskrail/guarded.py) change inference calls, tokens, cost or latency per independently verified
success, on the same model, tasks and acceptance checks as native execution?

## Conditions (all arms identical except the listed flag)
- Model: the router's `cheap` tier on the `anthropic` account (one model for every arm). Effort low. Max 25 turns, 600k tokens per run.
- Arms: `native` (no flags), `guarded` (`--guarded`: adds the run_plan tool and one prompt sentence), `evidence` (`--evidence-refs`),
  `guarded+evidence`.
- Tasks (fixed): parse_kv, slugify, window_sums, multi_bug, rename_refactor, pipeline. Success = the task's check.py exit code, run by the
  harness after the agent exits. The agent's own claim is never used.
- Fresh work dir per run; no memory shared between runs; guarded state is per task run.

## Design and stopping
- Blocks of 24 runs (6 tasks x 4 arms), order shuffled within the block (seed in freeze.json). Up to 10 blocks.
- Hard cap USD 3.00: the router refuses calls past the account credit (private ledger copy), and no new block starts if
  spent + 1.3 x worst block cost would exceed 95% of the cap. The throwaway smoke run (one trivial task, excluded) counts against the cap.
- No run is dropped, repeated or replaced after seeing results. Infrastructure failures count as failures with the reason recorded.

## Measures (per run)
Success; inference calls; input, cache-read, cache-write and output tokens; USD from the router ledger (list price x provider usage);
wall-clock; plans submitted / halted / rejected, steps executed, steps reused, bypassed model requests (from certificates).
Primary: USD per verified success and tokens per verified success, by arm. Secondary: calls and latency per run.

## Analysis (frozen)
Per arm: success count with Wilson 95% interval; sums and medians of the measures above; USD and tokens per verified success.
Paired view: per (task, block), difference of each guarded arm minus native, over blocks where BOTH succeeded.
No significance test is used to claim an effect. With at most 10 runs per task per arm, only large differences are discussed, and only
as descriptive. Any arm with fewer successes than native is reported as such, per task.

## What would change the plan
Nothing in this file is edited after launch. Findings that suggest a better design go into a new preregistration for the next experiment.
