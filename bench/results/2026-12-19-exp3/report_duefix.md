# Experiment 3 results (32 runs)

MEASURED. Provider-reported tokens; USD = ledger (list price x tokens). One model, six tasks, synthetic history: see bench/exp3/PREREG.md.

| arm | runs | success (95% CI) | calls/run | median input tokens/call | max input/call | total tokens/run | cache read/run | cache write/run | output/run | USD/run | USD per success | median latency s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A long | 8 | 7/8 (53%-98%) | 6.1 | 83,723 | 85,453 | 512,039 | 423,600 | 84,841 | 3,583 | 0.0166 | 0.0190 | 27 |
| B compact | 8 | 6/8 (41%-93%) | 5.6 | 82,496 | 85,877 | 469,128 | 380,779 | 84,750 | 3,586 | 0.0162 | 0.0216 | 26 |
| C bounded (exp2 design) | 8 | 8/8 (68%-100%) | 18.6 | 6,309 | 11,313 | 125,874 | 73,080 | 46,753 | 5,989 | 0.0096 | 0.0096 | 52 |
| E incremental | 8 | 7/8 (53%-98%) | 11.2 | 10,798 | 20,672 | 130,686 | 109,762 | 17,319 | 3,580 | 0.0051 | 0.0058 | 33 |

## Paired differences vs A (same task and block), mean with bootstrap 95% CI

| arm | n pairs | d total tokens | d USD | d calls | d median input/call |
|---|---|---|---|---|---|
| B compact | 8 | -42,910 [-148,061, 40,644] | -0.0004 [-0.0016, 0.0005] | -0.5 [-1.8, 0.5] | -734 [-1,348, -130] |
| C bounded (exp2 design) | 8 | -386,164 [-481,426, -309,468] | -0.0071 [-0.0082, -0.0060] | 12.5 [11.2, 13.8] | -77,178 [-77,701, -76,634] |
| E incremental | 8 | -381,352 [-466,534, -309,150] | -0.0116 [-0.0125, -0.0108] | 5.1 [3.9, 6.5] | -72,836 [-73,933, -71,877] |

## Paired differences vs B compact

| arm | n pairs | d total tokens | d USD | d calls |
|---|---|---|---|---|
| C bounded (exp2 design) | 8 | -343,254 [-398,259, -296,300] | -0.0066 [-0.0072, -0.0061] | 13.0 [11.9, 14.2] |
| E incremental | 8 | -338,442 [-382,937, -298,117] | -0.0111 [-0.0117, -0.0107] | 5.6 [4.8, 6.5] |

## Research targets (hypotheses; n is small)

- T1 total tokens: E vs A +74.5% reduction, E vs B +72.1% (target >= 90%)
- T2 actual USD: E vs A +69.6%, E vs B +68.8% (target >= 50%)
- T3 success: E 7/8, A 7/8, B 6/8
- T4 calls: E 11.2/run vs experiment-2 bounded arm 23.1/run (reference C here: 18.6; long 6.1; compact 5.6)

## Success by task (successes/runs)

| task | A long | B compact | C bounded (exp2 design) | E incremental |
|---|---|---|---|---|
| due_dates | 7/8 | 6/8 | 8/8 | 7/8 |

## Violations by historical constraint (count of runs)

| fact | A long | B compact | C bounded (exp2 design) | E incremental |
|---|---|---|---|---|
| F9 | 1 | 2 | 0 | 1 |

## Context omission failures

Failed runs whose violated constraint is a required fact of the task. 'retrieval omission' = the fact's source document was never in context (bounded: never shown or fetched; compact: summary dropped it); 'use failure' = it was in context and the rule was still violated.

| arm | failed runs | omission: source not in context | use failure: in context, violated | other (no tagged violation) |
|---|---|---|---|---|
| A long | 1 | 0 | 1 | 0 |
| B compact | 2 | 0 | 2 | 0 |
| C bounded (exp2 design) | 0 | 0 | 0 | 0 |
| E incremental | 1 | 0 | 1 | 0 |

## Orchestration accounting (mean per run)

| arm | nodes | groups | retrieval ops (recall) | escalations | compactions | rebuilds | forced advances |
|---|---|---|---|---|---|---|---|
| A long | 0.0 | 0.0 | 0.0 | 0.00 | 0.00 | 0.00 | 0.00 |
| B compact | 0.0 | 0.0 | 0.0 | 0.00 | 0.00 | 0.00 | 0.00 |
| C bounded (exp2 design) | 7.0 | 0.0 | 0.1 | 0.00 | 0.00 | 0.00 | 0.00 |
| E incremental | 0.0 | 3.0 | 0.1 | 0.00 | 0.00 | 0.00 | 0.00 |
