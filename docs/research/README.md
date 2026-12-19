# Research notes and experiment reports

Everything here is measured work behind TaskRail's design, including **negative results**. None of it is a product claim; the README states what is supported.

| document | what it is | outcome |
|---|---|---|
| [PILOT_RESULT.md](PILOT_RESULT.md) | guarded execution, 240 runs on six small tasks | cut no requests on short tasks; slightly more tokens |
| [EXP2_RESULT.md](EXP2_RESULT.md) | bounded context vs long context and ordinary compaction | -73% tokens, but success not shown non-inferior |
| [EXP3_RESULT.md](EXP3_RESULT.md) | bounded context with fewer calls | the four targets were **not** jointly met |
| [EXP4_RESULT.md](EXP4_RESULT.md), [EXP4_FOLLOWUP.md](EXP4_FOLLOWUP.md) | six supervision policies (interrupts, reviews) | **negative**: no policy beat the unsupervised worker; the follow-up lists the experiment's own defects |
| [EXP5_PROPOSAL.md](EXP5_PROPOSAL.md) | design for a calibrated follow-up | **deferred, not run** |
| [INTERRUPTS.md](INTERRUPTS.md), [GUARDED_EXECUTION.md](GUARDED_EXECUTION.md) | the experimental mechanisms the experiments tested | experimental, off by default |
| [AUDIT_METHOD.md](AUDIT_METHOD.md), [AUDIT_REPORT.md](AUDIT_REPORT.md), [case-study/](case-study/) | local transcript audit of cache and token spend | measured on the author's own logs |
| [LEDGER_SQLITE.md](LEDGER_SQLITE.md), [HARNESSMM_INTEGRATION.md](HARNESSMM_INTEGRATION.md), [DOGFOOD.md](DOGFOOD.md) | design notes | not wired in / informational |

Raw data and frozen designs live in `bench/`. Preregistration files there are hash-frozen and keep their original relative links: before the 0.1 release these documents lived directly under `docs/`; they are now here.
