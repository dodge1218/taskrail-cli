# Benchmark figures, checked against source records (2026-12-21)

**Older figures, kept as a record.** For current claims use the [scoreboard](../SCOREBOARD.md): the repeat of the 73.5% test gave 72% fewer tokens, 38% less cost and fewer passes (43 against 50 of 60). The pooled 48% and the five-pair 45% and 79% are no longer used as headlines.

Each figure keeps its own measurement boundary. None of them is a universal saving or a quality-equivalence claim.

| Figure as cited | Source value | Boundary | Source | Status |
|---|---|---|---|---|
| ~6% original ambition | not found in the repo | target, not a measurement | owner statement | REPORTED |
| 73.5% processed-token reduction | -73.5% tokens/run (CI -75.4 to -71.2) | exp2: 6 synthetic coding tasks, claude-haiku-5-5, 60 pairs, long vs bounded | `benchmarks/RESULTS.md` | MEASURED |
| 36.1% modeled cost reduction per verified success | **-36.3%** list-price $ per verified success | same exp2 runs; success delta -3.3 points, CI [-17.0, +10.5], inconclusive | `benchmarks/RESULTS.md` | MEASURED tokens, MODELED $; the cited 36.1% is a transcription error |
| 48% modeled cost reduction per run, 70 pairs | -48% USD/run; success +0.029 [-0.086, +0.143] | pooled exp2 + exp3 + due-dates re-analysis at Haiku 5.5 cache-adjusted prices, synthetic tasks | `docs/research/EFFICIENCY_ROLLUP.md` | MEASURED tokens, MODELED $ |
| 45% modeled cost reduction per run, second provider | -45% USD/run (CI -$0.058 to -$0.030 per run) | gpt-5.4-mini, 5 complete pairs (block 0); success 4/5 bounded vs 5/5 long | `docs/research/LIVE_MEASUREMENTS_2026-12-21.md` | PRELIMINARY |
| ~79% processed-token reduction, second provider | 139k vs 658k tokens/run = -78.9% | same 5 pairs | same | PRELIMINARY |

**Quality:** no result establishes quality equivalence. The pooled success CI spans -9 to +14 points, and the
second-provider sample is too small.
