# Experiment 2 preregistration (frozen before any measured run)

Authorization: user brief of 2026-12-18, "Approve Experiment 2 with an initial incremental expenditure cap of $10", staged validation plus
initial controlled experiments, stop at the cap. No publishing, no contact. The guarded-execution result of experiment 1 (negative) is preserved
unchanged (docs/PILOT_RESULT.md).

## Hypothesis (to be falsified, not promised)
H1: bounded-context execution with deterministic selective context reconstruction keeps verified success within noise of a single long-context
agent while processing substantially fewer input tokens per model call and fewer total tokens.
H2: with prompt caching, the USD advantage is much smaller than the token advantage (a long context re-read at the cache-read rate is cheap).
H3: ordinary compaction loses historical constraints (context omission failures) that bounded retrieval keeps or loses differently.
H4 (secondary): guarded substitution on mechanical nodes only does not add the overhead measured in experiment 1.

## Workload
One fictional but realistic project ("ledgerkit": small stdlib Python invoicing library) with ~70 documents of accumulated history
(ADRs incl. a superseded chain, session handoff notes with reverted attempts, incident postmortems, tickets, team notes), written once by the
cheap model from briefs and frozen with hashes. Eleven historical constraints F1..F11 (bench/exp2/facts.py) are planted verbatim in their single
source document; they are the ONLY source of rules that hidden checks enforce (not the task text, not the code). Roughly 85% of the history is
unrelated background (distractors), as in a real project. Six tasks, each 6-8 numbered steps, each with a hidden check.py (run by the harness,
never by the agent) that prints `VIOLATION Fn` per broken constraint. Checks were validated: fixture fails, oracle solution passes, six deliberate
wrong solutions are caught with the right tag (validate_tasks.py).
Honest limits: synthetic history, small project (~55k tokens of history, not a 185k-token real session), one model, six tasks.

## Arms (same model claude-haiku-5-5, effort low, tools, permissions, turn and token caps)
A long: all history preloaded in the first user message; never compacted.   B compact: same, plus ordinary compaction when a call's input exceeds 90k tokens (90% of a notional 100k working window, which is also Haiku 5.5's list-price tier boundary) (one extra model call writes a summary; conversation restarts from task + summary).
C bounded: coordinator splits the task text into its numbered steps (deterministic); each step is a fresh node with a prompt assembled by code (goal, step, state of earlier nodes, BM25 + one-hop dependency retrieval of history chunks, query = the step text only, within a 5k-token (chars/4 estimate) budget, references for the rest); tools recall (code-only retrieval) and escalate (re-run with a 16k-token view and an index, then with the full history).
D bounded_guarded: C plus the run_plan tool offered only on mechanical steps (those beginning run/verify/execute/confirm).

## Measures
Per run, from provider-reported usage via the router ledger: model calls (nodes, escalated re-runs, compaction, retries all counted), input tokens per call
(the "active context per decision": mean/median/max), total tokens, cache read, cache write, output, USD, wall-clock latency, retrieval operations,
escalations, compactions, independent success (check.py), violations by fact id, and whether each required fact's source document was in context
(bounded: shown or fetched; long: initially, and for compact whether the summary still names the source).
Context omission failure = a failed run whose violations are required facts of that task; split into retrieval omission (source never in context)
versus use failure (in context, still violated). Orchestration cost is the code itself (free) plus every model call; none is excluded.
Analysis: per-arm totals; USD and tokens per verified success; paired differences versus A by (task, block) with bootstrap CIs; Wilson CIs for success.
No outcome-based exclusion. Failed, timed-out and capped runs count as failures with their cost.

## Procedure and stop rules
Stage 0 synthetic validation (free): unit tests with a scripted model; check validation. Stage 1 history generation (counted against the cap).
Stage 2 smoke: one task once per arm (excluded from results, counted against the cap). Stage 3 main: blocked randomization (each block runs every
task x arm once in a seeded random order) until the next block would pass the stop line ($9.00 of the $10 cap, using the worst observed block
cost x 1.25), enforced by a private router config with a hard USD credit and its own ledger. Nothing is dropped, re-run or edited after launch.
Efficiency claims are limited to what these data show; this is an instrumentation-and-signal experiment, not a general result.

## Changes made after the first smoke run and before freezing (disclosed; smoke rows are excluded from results)
The first smoke (task export_columns, one run per arm, $0.05) showed: (1) compaction at 50k tokens fired at turn 2 because the history alone is ~80k real
tokens, so it was not "ordinary" mid-work compaction: threshold raised to 90k; (2) the check's changelog pattern rejected a legitimate two-reference form
"(TKT-244, ADR-023)": pattern widened to one or more refs, and every arm had been failing on it; (3) the retrieval query included the first 300 characters of
the task goal, which swamped short steps (the changelog decision record ranked first for the bare step but was never shown): query is now the step text only.
For (3) the offline fact-source recall (does each required fact's source document appear in some node's 5k view; MEASURED, free, deterministic) was
11/19 with the goal prefix and 18/19 with the step only; a heading-weight knob was tried at 1, 3 and 5 and did not help, so it stays at 1. This offline recall
is optimistic: the steps were written by the experimenter, who knew the facts, so the step wording is retrieval-friendly by construction. The tuning used the
same facts the experiment measures; treat bounded-arm retrieval results as an upper bound on what BM25 achieves on less friendly step wording.
Also added: a MODELED tier-adjusted USD (5x list price for any call with more than 100k input tokens), because the router prices every call at the base rate.

## Second pre-freeze change (after smoke run 2) and run parameters
The smoke run showed that runs sharing an identical prompt prefix read each other's prompt cache (the first long run paid the 80k-token cache write, later arms
got it free), so arm order would decide who pays. Every run now carries a unique session nonce at the start of its system prompt (TASKRAIL_CACHE_NONCE), making every
run a cold session that pays its own cache write; caching WITHIN a run is untouched. Within a block, 3 runs execute concurrently (blocked randomization unchanged);
latency is therefore measured under load, equally across arms by randomization. Planned: 10 blocks (6 tasks x 4 arms = 240 runs, est. $4-6), stop line $9.00.
