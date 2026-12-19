# Guarded execution (taskrail/guarded.py)

Credit: guarded decision reuse and certified substitution come from HarnessMinusMinus (Jiang, Xu, Gao, Zhao; arXiv:2610.32813,
Apache-2.0). This is an independent Python implementation of the idea. No HarnessMM code is included (see NOTICE).

## How it works
`taskrail-router --guarded` adds one tool, `run_plan`. The model submits literal shell steps with guards, dependencies and
optional conditions. The rail validates the WHOLE plan first (nothing runs if anything is wrong), then executes it with the same
executor as the native `run` tool, and returns receipts at the first failed guard. Each step writes a certificate line
(`certificates.jsonl`: plan hash, command hash, exit code, stdout/stderr hashes, guard, state hash before, bypassed model requests).
`--evidence-refs` additionally sends an identical large output once per task and a reference afterwards.

## Safety invariants and the test that enforces each
| Invariant | Test (tests/test_guarded.py) |
|---|---|
| Never more permissive than the native tool: same denylist, same executor; riskier commands (push, rm -r, curl, pip install...) go back to the model as direct tool calls | denied_and_approval_commands_reject_the_whole_plan_untouched, RouterIntegrationTests |
| Malformed plans execute nothing | malformed_plans_are_rejected_without_executing |
| A failed guard returns control; later steps never run | failed_guard_returns_control_and_skips_the_rest |
| A step declared `pure` that changes any file halts the plan and taints the command | pure_step_that_changes_files_is_a_violation_and_tainted |
| Stale decisions: a file the plan depends on changed since the model last saw it | stale_read_halts_before_any_step_runs |
| No duplicate side effects: an identical `write` command is refused unless declared idempotent | duplicate_write_is_refused_unless_idempotent |
| No automatic retry: an identical halted plan on an unchanged tree is refused | no_automatic_retry_of_an_identical_failed_plan |
| Budgets: steps per plan, steps per task, wall time; plan authoring is an ordinary budgeted model call | budgets |
| State is per task, never shared | state_persists_and_is_per_task |

Not covered, by design: the denylist is not a sandbox (it never was; see router.py). A command can still reach outside the work tree;
the state diff only sees the work tree.

## The 13 ideas, honestly
| Idea | Status |
|---|---|
| Multi-step conditional plans | implemented (DAG, `when`, `on_fail`) |
| Dependency-aware parallel execution | implemented for independent pure steps |
| Reuse of verified computations | implemented (pure steps keyed by command + tree hash; per task) |
| Content-addressed evidence references | implemented, per task, in the model's context |
| Local deterministic verification before more reasoning | guards and `check.py` style acceptance only |
| Deterministic plan optimization (recursive-optimization seed) | implemented (`optimize_plan`: dedupe, transitive reduction; accepted only if outcome-equal on synthetic scenarios and cheaper) |
| Automatic detection of unnecessary model-to-tool boundaries | offline only, in `taskrail-audit` (headroom + motifs) |
| Hierarchical graphs with bounded context per node | not built; see findings, this is where the audit says the money is |
| Selective context reconstruction, incremental context updates | not built |
| Dynamic deterministic/reasoning partitioning | not built (the model partitions by authoring a plan) |
| Adaptive model selection by demonstrated difficulty | not built |
| Event-driven inference instead of loops | not built |
| Cross-agent elimination of redundant evidence | not built (audit: cross-agent repeats were small in our corpus) |
