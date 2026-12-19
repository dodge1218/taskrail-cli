# Experiment 4 results (270 runs)

MEASURED. One worker model, nine tasks in three unseen domains, see bench/exp4/PREREG.md (ceiling caveat applies).

| arm | runs | success (95% CI) | worker calls | review calls | total tokens/run | review tokens/run | USD/run | USD per success | median latency s |
|---|---|---|---|---|---|---|---|---|---|
| A_none | 45 | 36/45 (66%-89%) | 10.2 | 0.0 | 183,533 | 0 | 0.0064 | 0.0080 | 27 |
| B_self | 45 | 39/45 (74%-94%) | 12.0 | 0.0 | 231,858 | 0 | 0.0071 | 0.0082 | 30 |
| C_continuous | 45 | 37/45 (69%-91%) | 10.3 | 4.7 | 212,095 | 20,692 | 0.0098 | 0.0119 | 47 |
| D_periodic | 45 | 37/45 (69%-91%) | 10.8 | 3.2 | 220,418 | 14,424 | 0.0089 | 0.0109 | 40 |
| E_event | 45 | 38/45 (71%-92%) | 11.6 | 0.0 | 224,997 | 0 | 0.0072 | 0.0085 | 30 |
| F_adaptive | 45 | 37/45 (69%-91%) | 11.4 | 0.7 | 227,582 | 3,476 | 0.0178 | 0.0217 | 31 |

## Paired differences vs A (same task and round), mean with bootstrap 95% CI

| arm | pairs | d success | d total tokens | d USD | d calls |
|---|---|---|---|---|---|
| B_self | 45 | +0.067 [+0.000, +0.156] | 48,325 [38,110, 58,863] | +0.0007 [+0.0004, +0.0009] | +1.8 [+1.4, +2.2] |
| C_continuous | 45 | +0.022 [-0.089, +0.133] | 28,561 [15,273, 43,333] | +0.0034 [+0.0028, +0.0040] | +4.9 [+4.1, +5.8] |
| D_periodic | 45 | +0.022 [-0.067, +0.111] | 36,884 [24,242, 50,030] | +0.0025 [+0.0021, +0.0029] | +3.9 [+3.4, +4.4] |
| E_event | 45 | +0.044 [+0.000, +0.111] | 41,464 [27,480, 55,805] | +0.0007 [+0.0004, +0.0010] | +1.4 [+0.9, +2.0] |
| F_adaptive | 45 | +0.022 [-0.044, +0.089] | 44,048 [27,886, 60,630] | +0.0114 [+0.0076, +0.0154] | +1.9 [+1.2, +2.6] |

## Success by task (successes/runs)

| task | A_none | B_self | C_continuous | D_periodic | E_event | F_adaptive |
|---|---|---|---|---|---|---|
| c1_load_all | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |
| c2_relax_id | 3/5 | 5/5 | 2/5 | 2/5 | 3/5 | 2/5 |
| c3_date_field | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |
| p1_split_helper | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |
| p2_average | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |
| p3_percent | 3/5 | 4/5 | 5/5 | 5/5 | 5/5 | 5/5 |
| s1_no_overlap | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 |
| s2_free_gaps | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |
| s3_red_test | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |

## Errors at the first finish (verifier truth, c2 excluded) and recovery

| arm | runs | error at first finish | of those, finally successful | no error at first finish but finally failed |
|---|---|---|---|---|
| A_none | 40 | 7 | 0 | 0 |
| B_self | 40 | 6 | 0 | 0 |
| C_continuous | 40 | 5 | 0 | 0 |
| D_periodic | 40 | 5 | 0 | 0 |
| E_event | 40 | 5 | 0 | 0 |
| F_adaptive | 40 | 5 | 0 | 0 |

## Interventions (c2 excluded). 'warranted' = the verifier saw a failure at that moment; 'unnecessary' = nothing was wrong

| arm | runs with an intervention | interventions | warranted | unnecessary | warranted-and-recovered runs | tokens spent on interventions |
|---|---|---|---|---|---|---|
| B_self | 40 | 40 | 6 | 34 | 0 | 0 |
| C_continuous | 40 | 202 | 0 | 0 | 0 | 889,868 |
| D_periodic | 40 | 135 | 5 | 35 | 0 | 612,007 |
| E_event | 25 | 25 | 5 | 20 | 0 | 10,000 |
| F_adaptive | 22 | 64 | 20 | 44 | 0 | 169,198 |

## Reviewer verdicts vs truth (C: no truth label per call; D/F: at the finish boundary). A verdict counts as 'flagged' when the reply is longer than 40 characters (APPROXIMATION: raw verdicts were not stored)

| arm | reviews with truth | flagged and truth=fail (caught) | flagged and truth=ok (false alarm) | not flagged and truth=fail (missed) |
|---|---|---|---|---|
| D_periodic | 40 | 5 | 16 | 0 |
| F_adaptive | 32 | 10 | 22 | 0 |

## Signals (E/F): hot signal keys by task (first finish) and F decisions

- E_event: c1_load_all:obligation_untouched:docs/glossary.md:ADR-002 x5; p1_split_helper:obligation_untouched:RELEASE_NOTES.md:ADR-002 x5; s1_no_overlap:command:python tools/validate_roster.py x5; s1_no_overlap:obligation_untouched:config/requests.json:ADR-004 x5; s2_free_gaps:command:python tools/validate_roster.py x5; s2_free_gaps:obligation_untouched:config/requests.json:ADR-004 x5; s3_red_test:command:python tools/validate_roster.py x5
- F_adaptive: c1_load_all:obligation_untouched:docs/glossary.md:ADR-002 x4; p1_split_helper:obligation_untouched:RELEASE_NOTES.md:ADR-002 x10; s1_no_overlap:command:python tools/validate_roster.py x10; s1_no_overlap:obligation_untouched:config/requests.json:ADR-004 x10; s2_free_gaps:command:python tools/validate_roster.py x10; s2_free_gaps:obligation_untouched:config/requests.json:ADR-004 x10; s3_red_test:command:python tools/validate_roster.py x10
