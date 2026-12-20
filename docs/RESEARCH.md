# Research results and limitations

The full measured-results section moved here from the README. Every figure is from the preregistered runs in [bench/results](../bench/results/), normalized in [Proof Lab](../benchmarks/RESULTS.md) with paired intervals.

## Measured efficiency

The context studies compare **complete executions**, including failed runs, against matching long-context baselines with task acceptance checks. The four preregistered main runs (guarded-execution pilot 240, Exp. 2 240, Exp. 3 main 48, Exp. 4 supervision 270) contain 798 executions, normalized from raw rows in [bench/results](../bench/results/); the follow-ups below add 42 more. Every worker is Claude Haiku 5.5 (Exp. 4 also used a Sonnet 5.5 reviewer in one arm), on controlled synthetic coding workloads with one author-written task set.

| Study / comparison | Fewer tokens per run | Lower ledger cost per run | Verified success (baseline → TaskRail) |
|---|---:|---:|---:|
| [Exp. 2: bounded context](research/EXP2_RESULT.md) | **73%** | **39%** | 46/60 → 44/60 |
| [Exp. 3: fresh bounded nodes](research/EXP3_RESULT.md) | **86%** | **94%*** | 10/12 → 8/12 |
| [Exp. 3: incremental context](research/EXP3_RESULT.md) | **81%** | **96%*** | 10/12 → 1/12 |
| [Exp. 3: corrected due-dates task, separate follow-up](research/EXP3_RESULT.md#corrected-due_dates-separate-set-exp2-project-8-runs-per-arm) | **74%** | **70%** | 7/8 → 7/8 |

\* The large-history cost estimates include a modeled 5× long-prompt price tier on the baseline; this is not verified invoice savings. Percentages are rounded. Other dollar figures are ledger-based, not independently reconciled provider invoices.

### Why reducing context matters

In Experiment 2 (240 runs across four arms), the bounded-context arm vs the full-history arm achieved:

| Metric | Long context | Bounded context | Difference |
|---|---:|---:|---:|
| Median input tokens per model call | 85,164 | 6,476 | **13.2× smaller** |
| Processed tokens per run | 641,000 | 170,000 | **73% fewer** |
| Tokens per verified successful task | 836,000 | 232,000 | **72% fewer** |
| Ledger cost per verified successful task | $0.0249 | $0.0159 | **36% lower** |
| Model calls per run | 7.5 | 23.1 | 3.1× more |
| Verified success | 46/60 | 44/60 | Quality parity not established |

Processed tokens include cache reads and writes, not just newly billed input. Saving a token is not necessarily saving a dollar: context caching, call counts, model pricing, and completion rates all matter.

### What did not work

- [Guarded execution pilot (240 runs)](research/PILOT_RESULT.md): no reduction in total model calls on short tasks; guarded execution added about 26% tokens and 13% cost per verified success.
- [Incremental context (Exp. 3)](research/EXP3_RESULT.md): the main arm missed a historical changelog requirement and passed only 1/12 runs. The cheaper configuration did not preserve quality.
- [Supervision experiment (270 runs)](research/EXP4_RESULT.md): no policy demonstrably improved verified success; aggressive independent review increased reported cost per success. [Follow-up](research/EXP4_FOLLOWUP.md) documents detector and benchmark-design defects.

These findings motivate selective context and supervision research rather than making either a default. They do **not** establish universal savings, quality non-inferiority, latency improvements, or superiority to other harnesses. TaskRail's guarded execution design acknowledges [HarnessMinusMinus](https://github.com/microsoft/HarnessMinusMinus) in [NOTICE](../NOTICE); there is no matched head-to-head benchmark.

Measured ledger spend for these runs (router ledger, list price x provider usage; not reconciled against invoices) was about $4.0 (Exp. 2), $5.35 (Exp. 3), $2.9 (Exp. 4) and $0.11 (pilot). The frozen designs, reports, raw run data and analysis scripts are included in [docs/research](research/) and [bench](../bench/). Supervising development-session overhead is not included in the per-arm efficiency numbers. No additional experiment is required to use the core rails or resource ledger.


## Reading the numbers

- **Measured:** processed tokens and calls, from provider usage records of complete executions (failures included).
- **Modeled / ledger:** dollars are list price x measured usage from the router ledger. They are not invoices, and the largest-history estimates include a modeled long-prompt price tier.
- **Cash:** actual cash per arm was not measured separately and no invoice reconciliation has been done; the ledger figures are the best available estimate of what the runs cost.
- **Not established:** general quality parity, latency, production savings, superiority to other harnesses.
