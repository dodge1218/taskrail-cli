# Pilot report (instrumentation validation, NOT an efficacy claim)

commit 05da9c2e6d | model claude-haiku-5-5 | runs 240 | blocks 10 | cap $3.0

| arm | runs | success (95% Wilson) | calls | total tokens | cache-read | cache-write | USD | USD per success | tokens per success | median latency s | plans | halted | bypassed requests |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| native | 60 | 60/60 (0.94-1.00) | 182 | 294,643 | 209,102 | 46,997 | 0.0270 | 0.00045 | 4,911 | 5.08 | 0 | 0 | 0 |
| guarded | 60 | 59/60 (0.91-1.00) | 186 | 372,068 | 276,962 | 53,677 | 0.0300 | 0.00051 | 6,306 | 5.11 | 15 | 1 | 12 |
| evidence | 60 | 60/60 (0.94-1.00) | 181 | 293,397 | 200,957 | 53,860 | 0.0278 | 0.00046 | 4,890 | 5.16 | 0 | 0 | 0 |
| guarded+evidence | 60 | 60/60 (0.94-1.00) | 183 | 362,456 | 267,710 | 55,076 | 0.0292 | 0.00049 | 6,041 | 4.98 | 16 | 0 | 13 |

## Paired differences vs native (blocks where both succeeded; per-run mean of arm minus native)

| arm | pairs | calls | total tokens | USD | latency s |
|---|---|---|---|---|---|
| guarded | 59 | +0.05 | +1,224 | +0.00004 | +0.29 |
| evidence | 60 | -0.02 | -21 | +0.00001 | -0.02 |
| guarded+evidence | 60 | +0.02 | +1,130 | +0.00004 | +0.06 |

## Per task (successes / runs; mean calls)

| task | native | guarded | evidence | guarded+evidence |
|---|---|---|---|---|
| multi_bug | 10/10; 3.0 calls | 9/10; 3.1 calls | 10/10; 3.0 calls | 10/10; 3.1 calls |
| parse_kv | 10/10; 3.0 calls | 10/10; 3.0 calls | 10/10; 3.0 calls | 10/10; 3.0 calls |
| pipeline | 10/10; 3.1 calls | 10/10; 3.2 calls | 10/10; 3.0 calls | 10/10; 3.2 calls |
| rename_refactor | 10/10; 3.0 calls | 10/10; 3.2 calls | 10/10; 3.1 calls | 10/10; 3.0 calls |
| slugify | 10/10; 3.1 calls | 10/10; 3.1 calls | 10/10; 3.0 calls | 10/10; 3.0 calls |
| window_sums | 10/10; 3.0 calls | 10/10; 3.0 calls | 10/10; 3.0 calls | 10/10; 3.0 calls |

Failed runs: 1
- multi_bug / guarded / block 3: exit 0, timed_out False, FAIL: truncate tiny: got 'abc' want '...'

