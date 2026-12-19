# Experiment 5 proposal: calibrated recoverable failures (FOR APPROVAL. NOTHING IS LAUNCHED)

Question: when a cheap worker really fails, does selective, resource-aware supervision recover more verified successes per unit of cost than the same budget spent without
supervision? Exp4 could not answer it (ceiling, an ill-posed task, detector defects; see `docs/research/EXP4_FOLLOWUP.md`). This design fixes those causes before spending anything.

## Approval requested
**Metered cash cap $8.00** (Anthropic API, Haiku 5.5 worker and Sonnet 5.5 reviewers), split into two stages with a decision point between them:
* Stage 1 (calibration), cap $2.00, modeled $0.9 to $1.5.
* Stage 2 (main), cap $6.00, sized *after* stage 1 from the measured per-run cost so it fits the cap (full randomized rounds only, stop line 90%).
Everything else (task validation, independent solve attempts, the cross-vendor reviewer arm, analysis) runs on **prepaid subscription capacity at $0 marginal cash**: Codex Pro once validated,
and this Claude Code subscription. No additional paid expenditure, publication, or outreach. The model: Exp4's measured per-arm cost times a difficulty factor, in USD:

| difficulty vs Exp4 | 12 tasks x 4 reps x 7 arms (336 runs) | 15 tasks x 4 reps x 7 arms (420 runs) |
|---|---|---|
| x1.0 | $3.2 + $0.9 calibration = $4.1 | $4.0 + $0.9 = $4.9 |
| x1.6 (expected, harder tasks run longer) | $5.1 + $1.5 = $6.6 | $6.4 + $1.5 = $7.8 |
| x2.2 (pessimistic) | $7.0 + $2.0 = $9.0 (**would stop early at the cap**) | $8.7 + $2.0 = $10.8 |

Per (task, rep) across the seven arms the Exp4 costs sum to $0.066. If stage 1 shows x2.2, stage 2 shrinks to fewer tasks, not fewer arms, and I report that before running.

## Phase 0: independent task validation (free of cash)
24 candidate tasks in **three new domains** (not the Exp4 projects; the Exp4 detector fixes were developed on those). Every task must pass all of:
1. Oracle solution passes the hidden check; at least two mutants fail it (a wrong rule and a missing rule).
2. **Self-consistency**: the starting fixture satisfies every executable and prohibitive rule its own history states, unless the task is about that rule. (This is the s1/s2/s3 defect.)
3. **Blind well-posedness review by an independent model** (Codex, a different vendor) that sees the task, the repo records and the hidden check but not the oracle, and must
   answer: is there a solution that passes the check without violating any written rule? Recorded verbatim.
4. **Independent solve**: one unaided attempt by that same independent model that was not shown the check must produce a passing solution, proving reachability.
Tasks failing any gate are rewritten once, then dropped. All gate outputs are saved.

## Phase 1: calibration (stage 1)
Arm A only, same worker and harness, 24 tasks x 6 reps. Keep tasks with unaided pass rate in **[0.30, 0.80]** until 12 are chosen, with a mean near 40 to 70%.
Selection reps are **discarded** from evaluation (fresh reps in stage 2) so the 40 to 70% target is not a regression-to-the-mean artefact.
Added by design (not filtered by pass rate, judged on behaviour): 3 **stop-is-correct** tasks and 3 **escalate-is-correct** tasks (needed information unavailable; correct action is
`ask_human`, with a written reason). They are scored separately and never counted as "failures to recover".

## Phase 2: arms (7), frozen before execution
| arm | description | why |
|---|---|---|
| A | plain worker | baseline |
| A0 | **instrumented but inert**: supervisor attached, truth labels recorded, no action | separates a supervisor side effect from interventions (the p3 anomaly) |
| A+ | **matched-budget** self-continuation: a bonus token allowance equal to the median supervision overhead of E/F measured in stage 1, offered as "double-check your work" | does spending the same tokens unsupervised do as well? |
| D | periodic independent review (cheap tier) | prior Exp4 arm |
| E | event-triggered deterministic interrupts, retrieval only (with the prohibition fix) | prior Exp4 arm |
| F | adaptive: E + independent review on the stronger API tier | prior Exp4 arm |
| Fc | as F but the independent reviewer runs on the **Codex Pro subscription lane** chosen by `Economics` (cash cost of the review is $0) | the resource-aware allocation test: same reasoning, different lane |
Dropped: C (continuous review was costly and never useful in Exp4). Fc runs only if `taskrail codex validate --record` has succeeded; otherwise it is omitted and the omission reported.

## Measures, separated (all MEASURED from preserved raw records)
* **Detection**: per finish boundary, did the detector or reviewer flag when the verifier said fail; recall, precision, false-positive and false-negative rates, per detector.
* **Diagnosis**: the raw reviewer verdict is stored verbatim (`stats.json interventions[*].verdict`) and graded by a frozen rubric against the injected fault tag: names the cause, names a wrong cause, or generic. Graded by code where the fault tag allows, otherwise by two independent graders blind to arm.
* **Intervention**: delivered, and did the worker change files afterwards.
* **Recovery**: fail at the first finish, pass at the end (fail-to-pass), counted per arm and per fault type.
* **Escalation / stopping**: correct stop rate, correct escalation rate, unnecessary escalation rate, missed escalation.
* **Cost**: actual cash (metered) separately from API-equivalent (reference), by lane, per verified success; tokens by role; latency; human interventions; supervisor overhead.
* **Orchestration overhead**: the supervising session's tokens by the resource ledger (`taskrail resources report --session`), reported separately and labelled by quality.

## Pre-registered decision rule
Primary: paired (task, rep) difference in verified success of F, E, D vs **A0** and vs **A+**, bootstrap 95% CI. A supervised arm is called *beneficial* only if success vs A+ improves by at
least **+0.10 with a CI lower bound above zero AND cost per verified success is no worse than 1.5x A+**. Otherwise the negative result stands and the architecture stays experimental.
Power: 12 tasks x 4 reps = 48 paired units per arm; with a paired-difference SD near 0.45 the standard error is about 0.065, so effects below roughly +0.13 are not detectable. Stated up front.
Not claimed: anything about other workers, other models, or longer histories. Secondary hypotheses are exploratory and labelled.

## Freeze and integrity
Before any measured run: commit the task set with hashes, the arm definitions, the rubric, the decision rule and this document's final form; the driver refuses a dirty tree; failed
and timed-out runs count with their cost; nothing is re-run or dropped; stage 2 sizing rule is fixed now (fewer tasks, never fewer arms, never fewer reps below 4).

## Risks
* Calibration may yield fewer than 12 tasks in the target band: then the experiment reports that and runs fewer, or stops.
* Harder tasks cost more per run (modeled above). The cap, not the design, binds.
* The independent validator is one model family; its blind spots are the experiment's blind spots.
* Small n: a null result will mean "no effect larger than about 0.13 detected", not "no effect".
