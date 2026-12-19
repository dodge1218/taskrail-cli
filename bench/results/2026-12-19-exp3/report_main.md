# Experiment 3 results (48 runs)

MEASURED. Provider-reported tokens; USD = ledger (list price x tokens). One model, six tasks, synthetic history: see bench/exp3/PREREG.md.

| arm | runs | success (95% CI) | calls/run | median input tokens/call | max input/call | total tokens/run | cache read/run | cache write/run | output/run | USD/run | USD per success | median latency s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A long | 12 | 10/12 (55%-95%) | 7.1 | 189,950 | 198,624 | 1,351,178 | 1,150,207 | 193,838 | 7,117 | 0.1965 | 0.2358 | 47 |
| B compact | 12 | 8/12 (39%-86%) | 11.6 | 99,684 | 196,130 | 1,083,154 | 873,893 | 200,163 | 9,069 | 0.1805 | 0.2707 | 65 |
| C bounded (exp2 design) | 12 | 8/12 (39%-86%) | 23.2 | 6,522 | 18,629 | 192,466 | 125,905 | 58,083 | 8,418 | 0.0127 | 0.0191 | 68 |
| E incremental | 12 | 1/12 (1%-35%) | 14.7 | 17,600 | 31,349 | 261,196 | 227,422 | 27,810 | 5,932 | 0.0087 | 0.1046 | 49 |

## Paired differences vs A (same task and block), mean with bootstrap 95% CI

| arm | n pairs | d total tokens | d USD | d calls | d median input/call |
|---|---|---|---|---|---|
| B compact | 12 | -268,024 [-418,217, -117,359] | -0.0160 [-0.0258, -0.0060] | 4.5 [2.7, 6.2] | -91,614 [-136,222, -46,711] |
| C bounded (exp2 design) | 12 | -1,158,712 [-1,320,704, -1,009,554] | -0.1837 [-0.1951, -0.1730] | 16.1 [14.2, 17.8] | -183,291 [-184,656, -182,083] |
| E incremental | 12 | -1,089,982 [-1,257,232, -936,532] | -0.1877 [-0.1994, -0.1769] | 7.6 [6.0, 9.6] | -171,141 [-173,813, -168,602] |

## Paired differences vs B compact

| arm | n pairs | d total tokens | d USD | d calls |
|---|---|---|---|---|
| C bounded (exp2 design) | 12 | -890,688 [-953,926, -827,996] | -0.1677 [-0.1708, -0.1645] | 11.6 [9.8, 13.3] |
| E incremental | 12 | -821,959 [-876,887, -773,726] | -0.1718 [-0.1750, -0.1686] | 3.1 [0.7, 5.7] |

## Research targets (hypotheses; n is small)

- T1 total tokens: E vs A +80.7% reduction, E vs B +75.9% (target >= 90%)
- T2 actual USD: E vs A +95.6%, E vs B +95.2% (target >= 50%)
- T3 success: E 1/12, A 10/12, B 8/12
- T4 calls: E 14.7/run vs experiment-2 bounded arm 23.1/run (reference C here: 23.2; long 7.1; compact 11.6)

## Success by task (successes/runs)

| task | A long | B compact | C bounded (exp2 design) | E incremental |
|---|---|---|---|---|
| credit_note | 3/3 | 3/3 | 2/3 | 0/3 |
| export_json | 1/2 | 0/2 | 0/2 | 0/2 |
| late_fee | 2/2 | 2/2 | 2/2 | 1/2 |
| proration | 2/3 | 2/3 | 3/3 | 0/3 |
| swiss_region | 2/2 | 1/2 | 1/2 | 0/2 |

## Violations by historical constraint (count of runs)

| fact | A long | B compact | C bounded (exp2 design) | E incremental |
|---|---|---|---|---|
| F8 | 1 | 1 | 0 | 0 |
| F9 | 0 | 0 | 2 | 11 |
| G3 | 1 | 2 | 2 | 1 |
| G4 | 0 | 1 | 0 | 2 |

## Context omission failures

Failed runs whose violated constraint is a required fact of the task. 'retrieval omission' = the fact's source document was never in context (bounded: never shown or fetched; compact: summary dropped it); 'use failure' = it was in context and the rule was still violated.

| arm | failed runs | omission: source not in context | use failure: in context, violated | other (no tagged violation) |
|---|---|---|---|---|
| A long | 2 | 0 | 1 | 1 |
| B compact | 4 | 0 | 1 | 3 |
| C bounded (exp2 design) | 4 | 0 | 2 | 2 |
| E incremental | 11 | 11 | 0 | 0 |

## Orchestration accounting (mean per run)

| arm | nodes | groups | retrieval ops (recall) | escalations | compactions | rebuilds | forced advances |
|---|---|---|---|---|---|---|---|
| A long | 0.0 | 0.0 | 0.0 | 0.00 | 0.00 | 0.00 | 0.00 |
| B compact | 0.0 | 0.0 | 0.0 | 0.00 | 0.92 | 0.00 | 0.00 |
| C bounded (exp2 design) | 6.8 | 0.0 | 2.4 | 0.00 | 0.00 | 0.00 | 0.00 |
| E incremental | 0.0 | 3.8 | 0.7 | 0.00 | 0.00 | 0.00 | 0.00 |
