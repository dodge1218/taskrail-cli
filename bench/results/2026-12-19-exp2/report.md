# Experiment 2 results (240 runs)

MEASURED. Provider-reported tokens; USD = ledger (list price x tokens). One model, six tasks, synthetic history: see bench/exp2/PREREG.md.

| arm | runs | success (95% CI) | calls/run | median input tokens/call | max input/call | total tokens/run | cache read/run | cache write/run | output/run | USD/run | USD per success | median latency s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A long | 60 | 46/60 (65%-86%) | 7.5 | 85,164 | 93,727 | 641,214 | 548,248 | 87,611 | 5,339 | 0.0191 | 0.0249 | 31 |
| B compact | 60 | 53/60 (78%-94%) | 7.4 | 84,735 | 91,285 | 622,717 | 529,848 | 87,549 | 5,303 | 0.0189 | 0.0214 | 31 |
| C bounded | 60 | 44/60 (61%-83%) | 23.1 | 6,476 | 15,513 | 169,952 | 109,346 | 52,599 | 7,946 | 0.0116 | 0.0159 | 60 |
| D bounded+guarded | 60 | 43/60 (59%-81%) | 23.4 | 6,632 | 17,305 | 176,331 | 113,845 | 54,400 | 8,025 | 0.0120 | 0.0167 | 62 |

## Paired differences vs A (same task and block), mean with bootstrap 95% CI

| arm | n pairs | d total tokens | d USD | d calls | d median input/call |
|---|---|---|---|---|---|
| B compact | 60 | -18,497 [-73,538, 32,653] | -0.0002 [-0.0009, 0.0005] | -0.1 [-0.8, 0.5] | -303 [-635, 42] |
| C bounded | 60 | -471,263 [-520,162, -423,417] | -0.0075 [-0.0081, -0.0068] | 15.6 [14.7, 16.5] | -78,319 [-78,701, -77,955] |
| D bounded+guarded | 60 | -464,884 [-513,015, -418,736] | -0.0071 [-0.0078, -0.0065] | 15.9 [15.0, 16.8] | -78,160 [-78,537, -77,786] |

## Success by task (successes/runs)

| task | A long | B compact | C bounded | D bounded+guarded |
|---|---|---|---|---|
| due_dates | 5/10 | 8/10 | 0/10 | 0/10 |
| es_region | 8/10 | 10/10 | 8/10 | 6/10 |
| export_columns | 4/10 | 5/10 | 8/10 | 10/10 |
| multi_currency | 10/10 | 10/10 | 10/10 | 10/10 |
| rounding_bug | 9/10 | 10/10 | 9/10 | 9/10 |
| stack_discounts | 10/10 | 10/10 | 9/10 | 8/10 |

## Violations by historical constraint (count of runs)

| fact | A long | B compact | C bounded | D bounded+guarded |
|---|---|---|---|---|
| F1 | 0 | 0 | 2 | 2 |
| F10 | 6 | 4 | 2 | 0 |
| F4 | 0 | 0 | 1 | 2 |
| F5 | 3 | 1 | 10 | 10 |
| F7 | 2 | 0 | 2 | 4 |
| F9 | 3 | 2 | 0 | 1 |

## Context omission failures

Failed runs whose violated constraint is a required fact of the task. 'retrieval omission' = the fact's source document was never in context (bounded: never shown or fetched; compact: summary dropped it); 'use failure' = it was in context and the rule was still violated.

| arm | failed runs | omission: source not in context | use failure: in context, violated | other (no tagged violation) |
|---|---|---|---|---|
| A long | 14 | 0 | 14 | 0 |
| B compact | 7 | 0 | 7 | 0 |
| C bounded | 16 | 0 | 16 | 0 |
| D bounded+guarded | 17 | 0 | 17 | 0 |

## Orchestration accounting (mean per run)

| arm | nodes | retrieval ops (recall) | escalations | compactions | non-turn calls |
|---|---|---|---|---|---|
| A long | 0.0 | 0.0 | 0.00 | 0.00 | 0.00 |
| B compact | 0.0 | 0.0 | 0.00 | 0.03 | 0.03 |
| C bounded | 7.0 | 0.9 | 0.00 | 0.00 | 0.00 |
| D bounded+guarded | 7.0 | 1.2 | 0.00 | 0.00 | 0.00 |
