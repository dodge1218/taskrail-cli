# Experiment 3 preregistration (frozen before any measured run)

Authorization: owner brief of 2026-12-19, "Approve Experiment 3 with a $6 additional expenditure cap". Experiment 2 is preserved as recorded
(docs/EXP2_RESULT.md): it showed -73% tokens and -39% USD for fresh-node bounded context, quality non-inferiority NOT shown, 3x more calls than the long-context arm.
No publishing, no contact, repository stays private.

## Question and research targets (hypotheses, not conclusions)
Can bounded active context be combined with FEWER inference calls so that, versus ordinary compaction and native long context, all four hold at once:
T1 >= 90% fewer total tokens; T2 >= 50% lower actual USD; T3 equal or better independently verified success; T4 fewer calls than experiment 2's bounded arm (23.1/run).

## New mechanism: arm E "incremental" (taskrail/bounded.py, run_incremental), all deterministic code, no extra model calls
- adaptive step grouping: a step joins the current group if it is mechanical (run/verify) or its top-5 retrieved records overlap the group's (same working set), max 3 steps;
- ONE append-only conversation for the whole task (reusable working context, cache-aware assembly: the prefix is never rewritten, so cache reads replace re-processing and
  there is no cold cache write per step);
- project history is not in the prompt; it arrives as deltas with each group: only records not shown before, selected by BM25 + one-hop dependency expansion, query = the group's step
  text plus working-set terms (module stems and identifiers of files the agent has touched: dependency-aware retrieval that survives vague step wording);
- deterministic state machine: the model advances groups with the step_done tool, whose result carries the next group (no extra call at a boundary); a model that stops early is
  nudged twice then advanced by the coordinator (counted);
- selective escalation: escalate returns a wider (24k-token) delta inside the same conversation; recall is a code-only lookup; no wholesale restart and no full history;
- incremental updates / reconstruction: if a call's input exceeds 70k tokens the conversation is rebuilt deterministically from state (step summaries + changed files + fresh delta).

## Arms (same model claude-haiku-5-5, effort low, tools, permissions, caps)
A long (all history preloaded, never compacted)  B compact (ordinary compaction at 190k input tokens = 95% of a notional 200k window; the strongest quality baseline of exp 2)
C bounded (exp 2 fresh-node design, reference for T4)  E incremental (above).

## Workload (unseen: none of these tasks or facts existed in experiment 2)
History: the 71 experiment-2 documents plus 86 new ones (157 documents, about 130k estimated / ~180k real tokens, above the 150k requirement), generated once by the cheap model and frozen with hashes.
Five new constraints G1..G5 are planted verbatim MID-document (55-66% into the text, one at 30%) in documents whose titles do not name the topic (finance meeting minutes, partner call
notes, a customer-escalations review, a November incident, a session handoff). Five new tasks (late_fee, credit_note, export_json, swiss_region, proration), each stating the function
interface it needs (the due_dates lesson), with ambiguous step wording (e.g. "overdue charge" where the record says "late fee"; "contribution rules" for the changelog rule), cross-document
dependencies (swiss_region needs G4 plus F2, F7, F11, F9), and hidden checks that print VIOLATION tags. Checks validated: fixtures fail, oracle solutions pass.
Separately: due_dates with the specification corrected (tasks_duefix; original results preserved in experiment 2) on the experiment-2 project (80k history), same four arms.

## Measures, analysis, stop rules
Per run: all model calls (including compaction, nudges, escalations), input per call, total tokens, cache read, cache write, output, USD from the ledger with the long-prompt price tier
modeled in the ledger (5x above 100k input tokens, the list price of this model; conservative for caps), latency (4 runs concurrent), independent success, violations by fact id,
omission (source document never in context) versus use failure (in context, violated). Unit of randomization: one task x four arms in random order; rounds of units until the next
unit would pass the stop line. Paired differences vs A and vs B by (task, round), bootstrap CIs, Wilson CIs. Hard cap $6 via a private ledger; main set first (stop line $5.4), then
the corrected due_dates with what remains. Failed, timed-out and capped runs count with cost. Nothing dropped, re-run or edited after launch. n will be small (about 8-10 per arm);
this is a signal-and-instrumentation experiment and cannot establish non-inferiority.
Supervisor overhead: orchestration here is deterministic scripts; the model work was done through TaskRail's router directly (no native subagents). The owner-facing report states the
supervising session's own token use, measured from its transcript with taskrail.audit.

## Exploratory follow-up E2 (post hoc, NOT preregistered; added after the main run, before running it)
The main run showed arm E failing almost only on rule F9 (changelog format): its history delivery never contained ADR-040 (11 of 11 failures were source-not-in-context). Hypothesis for a
fix: a catalog (one line "id: title" per history record, 157 lines) in the opening message, fetchable with recall(ref=...). Arm `incremental_cat` = E + that catalog; nothing else changes.
Run on the same five tasks, 2 rounds, arm incremental_cat only (A, B, C are not re-run; comparison to the main-run arms is descriptive, not paired in time). Cap use: well under the remaining
$0.7. Results are reported separately and labelled exploratory.
