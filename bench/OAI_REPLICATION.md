# Cross-provider replication of the bounded-context result (design, fixed before any measured run)

Not experiment 5. Driver: `bench/oai_replication.py` (reuses `bench/exp3_run.py` unchanged).

- **Question.** With model, tools, tasks and hidden deterministic checks held constant, does the TaskRail bounded-context worker
  complete the tasks at lower cache-adjusted cost than the same worker carrying the project history in a long context?
- **Tasks.** The five experiment-2 tasks with a sound specification, plus `due_dates` with the corrected specification
  (`exp3/tasks_duefix`). Same 80k-token synthetic history. Public synthetic content only.
- **Arms.** `long` (history preloaded, never compacted) and `bounded` (taskrail/bounded.py). One code path on OpenAI
  through `taskrail/oai_messages.py`; stateless calls; a fresh cache nonce per run.
- **Primary outcome.** Paired (task, block) difference in list-price USD per run, split into fresh input, cache reads and
  output; success difference with a bootstrap 95% CI. Failed, capped and timed-out runs count with their cost.
- **Equivalence margin.** Bounded is "equivalent" only if the lower bound of the paired success difference is above -0.10.
- **Budget.** Private router config and ledger, hard token cap per invocation (`--token-cap`); the shared ledger is not written.
- **Status (2026-12-21).** Smoke run blocked: the configured free key returns HTTP 401 (last successful call 2026-12-19).
  No measured run has been made.

## Round 2 (pre-registered 2026-12-21 19:50 UTC, before any round-2 run)

- **Completed and kept:** round 1, block 0. It gave 5 complete pairs; stack_discounts was capped before it ran.
  No completed run is repeated. The 24 runs that the round-1 cap stopped before any model call, and 2 that stopped after
  one call, stay excluded.
- **Round 2:** one new block of all 6 tasks × 2 arms, unit order seeded with 20261222. The output goes to
  `repl_r2`, and the block is labeled block 1 when pooled.
- **Sample size:** 11 complete pairs if the round finishes, or fewer if it stops early.
- **Stopping rule:**
  - Start only after 00:00 UTC on 2026-12-22, with a hard token cap equal to 90% of the free daily allowance minus
    everything the shared ledger shows for the day.
  - The runner stops before a unit whose worst case would pass the cap.
  - Paid accounts are never used.
- **Analysis, fixed now:**
  - Paired bounded minus long, on cost (list USD per run, split by fresh, cache and output) and on success, with
    bootstrap 95% CIs.
  - Capped runs that made calls are counted with their cost.
- **Quality equivalence is not claimable at n = 11.** The margin of -0.10 needs far more pairs. The round can show cost
  direction and any gross quality loss, nothing more.
- **Further experimentation is justified only if** the cost CI excludes zero and the success difference is not clearly
  negative (upper CI bound ≥ 0), **and** a product decision depends on a tighter quality estimate. Otherwise stop and
  use the result as preliminary.
