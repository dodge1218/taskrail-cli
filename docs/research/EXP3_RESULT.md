# Experiment 3: bounded context with fewer inference calls

Status: complete, within the $6 cap (spent $5.35 of $6.00 incl. $0.07 history generation and $0.02 smoke). Everything MEASURED unless labelled. One model (Haiku 5.5, low effort),
one synthetic project (157 history records, about 180k real tokens), 5 new tasks. Preregistration: `bench/exp3/PREREG.md`. Raw rows, freezes and reports: `bench/results/2026-12-19-exp3/`.
Experiment 2 is untouched (`docs/research/EXP2_RESULT.md`).

## Headline: the four targets were NOT jointly met
Main run, 12 runs per arm (5 unseen tasks, 2-3 rounds; stopped by the preregistered spend line):

| arm | success | calls/run | total tokens/run | USD/run | USD per success |
|---|---|---|---|---|---|
| A long | 10/12 | 7.1 | 1,351k | 0.197 | 0.236 |
| B compact (at 190k) | 8/12 | 11.6 | 1,083k | 0.181 | 0.271 |
| C bounded (Exp2 design) | 8/12 | 23.2 | 192k | 0.0127 | 0.019 |
| E incremental (new, preregistered) | **1/12** | 14.7 | 261k | 0.0087 | 0.105 |

- T1 (>=90% fewer tokens): not met. E vs A -81%, E vs B -76%; C vs A -86%.
- T2 (>=50% lower actual USD): met on cost, E -95.6% vs A, -95.2% vs B (the ledger USD includes the MODELED 5x long-prompt tier for calls over 100k input tokens, which applies to A and B only; a no-tier recomputation was not done, so the gap is likely smaller without it).
- T3 (equal or better verified success): NOT met by E (1/12). Not shown for C either (8/12 vs A 10/12; CIs overlap widely, n is small).
- T4 (fewer calls than Exp2's 23.1): E 14.7 yes; but compaction/long use fewer calls still (11.6 / 7.1).

## Why E failed (honest diagnosis)
11 of 11 E failures were rule F9 (changelog format), and all 11 were context OMISSION: the record (ADR-040) was never delivered. Retrieval keyed on the step wording
("contribution rules") and working-set terms, and never surfaced it. The code was otherwise correct: ignoring F9 post hoc, E passes 9/12 (post hoc, not a result). Long context
sees everything and does not have this failure. This is the real cost of bounded context: recall of unsignposted rules.

## Exploratory follow-up (post hoc, not preregistered, labelled as such in the prereg)
E2 = E plus a one-line-per-record catalog (id: title) in the opening message so the model can fetch any record: 5/10 success, 14.6 calls, $0.0093/run. Better than E (1/12),
still below A/B/C. Different time and not paired with the other arms. Remaining failures: G3/G4 (use or retrieval) and F9 again. No claim of equality.

## Corrected due_dates (separate set, Exp2 project, 8 runs per arm)
Task text now states the interface. A 7/8, B 6/8, C 8/8, E 7/8. Calls/run: A 6.1, B 5.6, C 18.6, E 11.2. Tokens/run vs A: E -74%, C -75%. USD/run: A 0.0166, E 0.0051 (-70%).
So the Exp2 due_dates failures were mostly the under-specified task, as suspected (original Exp2 numbers stay as recorded). At 80k history (under the 100k price tier) all arms are close in cost.

## What this supports
- Bounded active context cuts tokens 75-86% and cost far more once the long arms cross the long-prompt price tier. MEASURED, with the tier MODELED.
- Fewer calls than fresh nodes is achievable (E 11-15 vs C 18-23) by grouping and one append-only conversation, and cache reads are higher (E 87% of input vs C 65%).
- Quality non-inferiority is NOT established. On unsignposted historical constraints, delta delivery lost rules that long context kept. Compaction was the strongest on due_dates but not on main.
- 90% token reduction with equal success was not achieved in the same arm.

## Caveats
Small n (8-12 per arm), one model, synthetic history written by a cheap model, retrieval and tasks authored by us (the E retrieval was not tuned on these tasks; the catalog follow-up was added after seeing the failure).
Latency measured with 4 concurrent runs. Stop line ended the third round early; arms stay balanced by construction. Supervisor overhead: orchestration was scripts; this supervising session's own
token use was NOT measured for this report.
