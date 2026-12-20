# TaskRail Proof Lab (alpha)

A small, open way to measure **baseline vs TaskRail** on your own workload and contribute the result for review. Everything is built on TaskRail's existing pieces: execution receipts (`proof.json`), the resource ledger's quality labels, and acceptance checks that TaskRail itself runs. Results: [RESULTS.md](RESULTS.md) (generated).

## Contribute in four steps

1. Copy [PROMPT.md](PROMPT.md) into your agent. It runs the benchmark with your own accounts and spend limits.
2. It produces `benchmark.json` (sanitized, validated, summary computed).
3. Read it. Remove anything you do not want public.
4. Open a pull request adding it as `benchmarks/submissions/<class>/<id>/benchmark.json` with the **benchmark** PR template (`?template=benchmark.md`). CI re-validates it deterministically and regenerates the tables.

Manual path: `taskrail-bench record ...` per run, then `taskrail-bench export runs.jsonl ...`, then `taskrail-bench validate benchmark.json`. Try it with no account and no cost: `python examples/proof_lab_demo.py`.

## Three evidence classes, never pooled

| class | meaning | folder |
|---|---|---|
| `controlled` | design and tasks fixed in advance, all runs reported (our own experiments are normalized here) | `submissions/controlled/` |
| `observational` | measurements from real work, no frozen design | `submissions/observational/` |
| `replication` | someone else re-running a submission (`replicates` names it) | `submissions/replications/` |

## What a submission contains

[Schema](../taskrail/data/benchmark-1.schema.json) `taskrail.benchmark/1`. Per run: task, arm, success, **verification receipt** (hash of the check output and, for normalized data, of the raw source row), processed tokens, calls, latency, and up to six cost fields that are **never combined**: `cash_usd`, `ledger_usd` (list price x provider usage), `api_equivalent_usd` (reference only), `free_credit_usd`, `compute_usd`, `subscription_tokens`. Every figure carries a quality label (observed, calculated, reported, estimated, unavailable). Security runs may add `outcome` and `human_review_minutes`.

## What is computed (never typed by hand)

Per arm: verified successes with a Wilson 95% interval, tokens per run and per verified success, each cost kind per run and per verified success.

Versus the baseline, **paired** whenever the same task and block exist in both arms (`--block`): the success difference with a Newcombe paired 95% interval, and token and cost changes with deterministic paired-bootstrap 95% intervals. A paired interval that includes 0 is reported as inconclusive. **Overlapping intervals are never equivalence**, and non-inferiority is only stated when you declared a margin up front (`taskrail-bench export --margin 0.1`) and the paired lower bound clears it. Unpaired data falls back to Wilson intervals, labelled as such. A cost kind is reported for an arm only if every run has it.

## What CI checks

`taskrail-bench validate` (schema; unique ids; baseline and arms; verified results need a receipt; replications name their target; no paths, emails, keys or IPs; the stored summary equals the recomputed one) and `taskrail-bench tables --check` (RESULTS.md is current). Both are deterministic and need no network or account.

## Domain profiles

Metric definitions for security research, scientific computing and model vetting: [domains/](domains/). They use sanitized history and authorized fixtures only.

## Honest limits

Proof Lab verifies that a submission is well-formed, internally consistent and private-data-free. It cannot prove a contributor ran what they say; receipts make results checkable, not trusted. Treat a single submission as an observation.
