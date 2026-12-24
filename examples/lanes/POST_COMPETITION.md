# Post-competition priorities (recorded 2026-12-21; not started)

Each item traces to a measured limit in `demo/README.md` or `RESULTS.md`. None is implemented in the competition build.

1. **Event-driven worker completion notifications.** Today the orchestrating agent learns about progress by calling
   `taskrail_status`. Push completion and failure events to the agent (an MCP notification or an OpenClaw wake-up)
   instead.
2. **Less supervisory status polling.** In the end-to-end demo the orchestrator spent 143,077 of 550,506 tokens (26%),
   mostly cached, on 13 status calls. Target: one call to start, one wake-up per significant event, one to collect.
3. **Reservation for orchestrator planning.** The 28,236 tokens the orchestrator spent before `taskrail_start` were
   measured but not reserved. Reserve an allowance at the first TaskRail call, not at start.
4. **Gateway restart and reservation recovery.** The controller runs inside the gateway's service and stops on a
   restart; its outstanding reservations stay held (safe, but stranded). Run the controller as its own service, and on
   start-up reconcile live reservations against provider-reported usage, then settle or release them.
5. **Verified findings vs. assessment completeness.** "Verified" proves each reported finding; it says nothing about
   what was not found (the demo: 6 of 8 planted issues verified, 2 never reported, while the agent said "all
   verified"). Report the two separately in every result, and require the agent's final answer to carry both.
6. **Further cache-aware orchestration.** Native OpenClaw was cheaper per verified issue in every benchmark run because
   one long session is 85-95% cached. Options to measure: a shared, stable prefix across worker sessions; reusing
   one warm session per lane across phases where context stays small; and choosing single-agent mode by measured
   cache share, not only carried context.

## Deferred comparisons and features (recorded 2026-12-21, not started)

Comparisons, each with matched tasks, models, reasoning settings, budgets and independent verification. Measure
verified outcomes, cache-adjusted cost, processed tokens, wall-clock time, human intervention, and failure and
recovery behaviour:

- native Claude Code, its subagents and agent teams, and an optimised native configuration;
- Claude Code with TaskRail;
- native Codex orchestration.

Features:

- TaskRail context management: native, pressure-based compaction, per-turn pruning and bounded modes, tested
  adversarially before any mode is recommended;
- a local lifetime resource ledger with opt-in, preview-first community reporting (off by default);
- portable skill and plugin packaging for Claude Code, Codex and OpenClaw;
- a lightweight native OpenClaw plugin, only if it removes polling or adds restart recovery that MCP cannot provide.
