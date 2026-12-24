# Capability matrix (status as of 2026-12-21)

| Diagnostic finding | Recommended capability | Where it comes from | Evidence status |
|---|---|---|---|
| Long, growing, multi-project sessions | Separate sessions + reference file; fresh session per phase | Native practice | Must be measured per user |
| Large cached context re-read every call | Bounded-context workers | TaskRail router `--mode bounded` | VALIDATED on our synthetic benchmark only (latest repeat, 60 pairs: 38% lower list USD, 43 against 50 of 60 passed) |
| Cache retention mismatch | 5-minute vs 1-hour retention | Runtime/API setting | EXTERNAL; replay is an estimate |
| AI review of checkable work | Executable acceptance checks | TaskRail check_command / proof gates, or the user's tests | VALIDATED on our benchmark (review +23-59% cost, no success gain) |
| Premium model on routine turns | Task priority classes (smaller tier / lower effort) | TaskRail `task_classes`, `--task-class` | MEASURED no saving on small tasks (48 pairs, -0% USD); untested on reasoning-heavy routine work |
| Large tool outputs in context | Output trimming with recoverable full logs | Not in TaskRail core; external tools (e.g. RTK, Apache-2.0) | EXTERNAL |
| Polling, repeated identical calls | Event-driven completion | Runtime notifications | NATIVE |
| External API failures and duplicates | Retry caps, idempotency, existence checks | User's wrapper | UNSUPPORTED in TaskRail |
| Native already cheaper | Keep native | none | VERIFIED when `--comparison` data shows it |
