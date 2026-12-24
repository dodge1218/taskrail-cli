# Live measurements on gpt-5.4-mini (free data-sharing key), 2026-12-21

Synthetic public tasks; hidden deterministic checks; private ledgers with hard token caps. Raw rows are kept outside the repo.

## 1. Long context vs TaskRail bounded workers (replication of experiments 2-3; design: bench/OAI_REPLICATION.md)

**Status:** block 0 only. The 4M-token cap was sized too small: the long arm used about 660k tokens per run, so blocks 1-2 were stopped by the cap before any work (24 runs with no model call, plus 2 runs stopped after one call). Those are excluded. n=5 pairs, so this is indicative, not conclusive.

Tokens and success: MEASURED (provider usage; hidden deterministic check). USD: MODELED at list price.

| arm | runs | success | tokens/run | fresh $ | cache-read $ | output $ | USD/run | USD per success |
|---|---|---|---|---|---|---|---|---|
| long | 5 | 5/5 | 658,186 | 0.04294 | 0.04491 | 0.00980 | 0.09765 | 0.09765 |
| bounded | 5 | 4/5 | 138,607 | 0.02555 | 0.00749 | 0.02105 | 0.05409 | 0.06761 |

Paired bounded minus long (same task and block), mean with bootstrap 95% CI:

| pairs | d success | d tokens/run | d USD/run | d USD relative |
|---|---|---|---|---|
| 5 | -0.200 [-0.600, +0.000] | -519,579 [-662,665, -373,122] | -0.04356 [-0.05818, -0.03033] | -45% |

| task | long success | bounded success | long USD/run | bounded USD/run |
|---|---|---|---|---|
| due_dates | 1/1 | 1/1 | 0.07592 | 0.05570 |
| es_region | 1/1 | 1/1 | 0.12060 | 0.05466 |
| export_columns | 1/1 | 1/1 | 0.07947 | 0.04315 |
| multi_currency | 1/1 | 1/1 | 0.09394 | 0.03720 |
| rounding_bug | 1/1 | 0/1 | 0.11830 | 0.07972 |

## 2. Task priority classes: basic profile vs standard (bench/prio_run.py)

**Result:** no saving on these tasks. They need under 5k tokens and little reasoning, so effort none vs low changes almost nothing.

Tokens and success: MEASURED (provider usage; hidden deterministic check). USD: MODELED at list price.

| arm | runs | success | tokens/run | fresh $ | cache-read $ | output $ | USD/run | USD per success |
|---|---|---|---|---|---|---|---|---|
| standard | 48 | 47/48 | 4,761 | 0.00213 | 0.00011 | 0.00214 | 0.00438 | 0.00448 |
| basic | 48 | 48/48 | 4,676 | 0.00230 | 0.00009 | 0.00198 | 0.00436 | 0.00436 |

Paired basic minus standard (same task and block), mean with bootstrap 95% CI:

| pairs | d success | d tokens/run | d USD/run | d USD relative |
|---|---|---|---|---|
| 48 | +0.021 [+0.000, +0.062] | -86 [-325, +147] | -0.00002 [-0.00016, +0.00014] | -0% |

| task | standard success | basic success | standard USD/run | basic USD/run |
|---|---|---|---|---|
| multi_bug | 7/8 | 8/8 | 0.00586 | 0.00563 |
| parse_kv | 8/8 | 8/8 | 0.00358 | 0.00338 |
| pipeline | 8/8 | 8/8 | 0.00515 | 0.00499 |
| rename_refactor | 8/8 | 8/8 | 0.00535 | 0.00612 |
| slugify | 8/8 | 8/8 | 0.00326 | 0.00325 |
| window_sums | 8/8 | 8/8 | 0.00310 | 0.00283 |

## Round 2 (run 2026-12-22 00:05 UTC, free key only) and pooled result
Round 2 ran 1 block (seed 20261222, gpt-5.4-mini, arms long/bounded, workers 2) after the free window reset. All calls settled on the free account; $0.905 list-equivalent, $0 paid (ledger settle rows dated 2026-12-22). Round 2 rows were relabelled block 1 and pooled with round-1 block 0 (private run records).

| measure | value |
|---|---|
| pairs | 11 (6 tasks; stack_discounts has one pair) |
| success, long vs bounded | 7/11 vs 7/11; paired d +0.000 [-0.455, +0.455] |
| tokens per run | 640,542 vs 142,584; d -497,958 [-600,196, -395,808] |
| USD per run (MODELED list) | $0.0963 vs $0.0549; d -$0.0414 [-$0.0515, -$0.0306], -43% |

Reading: the cost cut replicates (block 0 alone was about -48%; pooled -43%, CI excludes zero). Success is not distinguishable at n=11, and the CI is wide enough to hide a real quality loss. Negative result to keep: bounded failed `rounding_bug` in both blocks where long passed both, so the bounded context pack can drop a fact that task needs. Not a universal saving claim.
