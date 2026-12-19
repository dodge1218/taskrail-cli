# Experiment 2: bounded-context execution (MEASURED; one model, six tasks, synthetic history)

Design: `bench/exp2/PREREG.md` (frozen before the run; pre-freeze changes disclosed there). Full tables: `bench/results/2026-12-19-exp2/report.md`.
240 runs (6 tasks x 4 arms x 10 blocks), claude-haiku-5-5, every run a cold session, all failures kept, no run dropped or re-run. Spend for the whole
experiment stage (history generation, 2 smoke stages, 8 runs of an aborted first launch, the 240 runs): $4.0 of the $10 cap. The aborted launch crashed on a
harness path collision before any model call for the crashing run; its 8 rows are kept in `aborted_attempt1_results.jsonl`, not in the analysis.

| arm | success | calls/run | median input tokens/call | total tokens/run | USD/run | USD per success | tokens per success |
|---|---|---|---|---|---|---|---|
| A long context | 46/60 | 7.5 | 85,164 | 641k | 0.0191 | 0.0249 | 836k |
| B ordinary compaction | 53/60 | 7.4 | 84,735 | 623k | 0.0189 | 0.0214 | 705k |
| C bounded context | 44/60 | 23.1 | 6,476 | 170k | 0.0116 | 0.0159 | 232k |
| D bounded + guarded on mechanical nodes | 43/60 | 23.4 | 6,632 | 176k | 0.0120 | 0.0167 | 246k |

Paired vs A: C uses 471k fewer tokens per run (95% CI -520k to -423k), USD -$0.0075 per run (-39%), at 15.6 more calls per run.

## What the data supports
1. **Active context per decision fell about 13x** (85k to 6.5k median input tokens per call) and total tokens per run fell 73%. This is the mechanism working.
2. **USD fell far less than tokens (-39%)**, as H2 predicted: with prompt caching, a re-read long context costs 10% of base, while the bounded arm has three times
   the calls, re-writes a cold cache at every node (52k tokens written per run vs 88k) and emits more output. MODELED without any caching, input at list price:
   A $0.066 vs C $0.020 per run (-70%); so the dollar advantage depends on how much caching the provider gives you.
3. **Success was not shown equal.** 44/60 vs 46/60 overall (CIs overlap widely), but the per-task picture is not noise-free: C did far worse on `due_dates`
   (0/10 vs 5/10) and better on `export_columns` (8/10 vs 4/10). Ordinary compaction (B) had the highest success, 53/60, with no measurable saving over A.
4. **The `due_dates` deficit** is 20 of C's and D's 33 failures. All are the same rule F5: nodes implemented forward rolling correctly but added a
   `holidays=()` parameter that the caller must supply, so `due_date(issue, days)` ignored settings.json. The task text did not state the two-argument
   contract and the check enforces it, so this is partly an under-specified task, partly a real decomposition effect (a node that sees only its step and a small state record
   leaves integration to a later step that never wires it). Post hoc sensitivity, NOT preregistered: excluding `due_dates`, success is A 41/50, B 45/50, C 44/50, D 43/50.
5. **Context omission failures were zero in every arm** by my definition: in all 54 failed runs the violated rule's source document was in context
   (bounded: shown at some node; long: always; compaction: 2 of 60 runs compacted, and the summary named the source). Every failure was a *use* failure. The
   retrieval step was friendly by construction (the steps name the topic and were written knowing the facts; offline recall was tuned on these facts), so this
   is an upper bound for BM25, not evidence that omission does not happen. Escalations were 0 in all 120 bounded runs: the models never asked for the full history.
6. **Guarded substitution (D) added nothing**: 43 vs 44 successes and slightly higher cost. H4 is not supported; experiment 1's negative result stands.

## What it does not show
No order-of-magnitude cost reduction (USD -39%, -70% with caching removed in a model, tokens -73%). Quality parity is not demonstrated: the confidence
intervals are wide and one task dominates the difference. One model (a cheap one), six tasks written by the experimenter, a small synthetic project (80k-token
history, not a 185k-token real session), `chars/4` budget estimates, and no sensitivity to retrieval budget or node granularity. Compaction was almost never
triggered (history 80k, threshold 90k), so B is largely A with one extra rule; its higher success is not explained by this design.

## Next experiments (not run; need your approval and a cap)
Task-spec audit of `due_dates` (state the interface) and a rerun of that task alone; a retrieval-unfriendly step wording variant; larger histories
(150k+) where compaction really triggers and the 100k price tier bites A; node granularity (group adjacent steps) to cut the 3x call overhead; second model.
