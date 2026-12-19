# Selective attention: interrupts, obligations and budgeted escalation

Status: first implementation + FREE validation only (unit tests, offline replay of recorded runs). No paid run was made. A paid, preregistered comparison is proposed at the end and needs approval.
Code: `taskrail/interrupts.py` (primitives), `taskrail/bounded.py` `_Watch` (integration into the existing incremental mode via `--interrupts`), `tests/test_interrupts.py`,
`bench/interrupt_replay.py`, `bench/results/2026-12-19-exp3/interrupt_replay.md`. Experiments 1-3 are untouched.

## 1. The premise, challenged
"Independent systems for detection, reasoning, memory, inhibition, verification and control allocate intelligence better." What the evidence we already have says:
- Experiment 1: extra orchestration cost more and bought nothing. So separation is not free; a detector pays only if it is far cheaper than the supervision it replaces AND precise enough.
- Experiment 3's failure was an OMISSION: the worker never saw a rule. An omission produces no error, no failing test, no odd tool call. A "feeling that something is wrong" needs a symptom;
  here the only symptom is an ABSENCE (a file that should have changed, an entry in a form that was not followed). Anomaly detectors over the execution stream (repeated failures, token
  spikes, strategy shifts) cannot see it. What can is a register of obligations the project already states in its own records, checked against what the work did.
  So the useful brain analogy here is not "intuition", it is a cheap always-on index (long-term memory with a pinned obligation set) plus an inhibitory gate at the "I am done" boundary.
- Detection without diagnosis is only valuable if the cheapest next action is cheap. Here it is: deliver the 1-3 flagged records (about 90 tokens) and let the worker re-check. No independent model reasoning was needed.
- Risks we should not hide: a detector tuned on data we have seen is optimistic; adaptive thresholds can learn to ignore a real rule (hence pinned classes); a held finish costs an extra model turn; many "continue" decisions are the success case and are invisible.

## 2. What was built (small, deterministic, no model call inside the detector path)
- `Signal`: source, run, kind, evidence, importance, confidence, consequence, recommended allocation (cheapest action first). No diagnosis field by design.
- `Accumulator`: same-key signals reinforce (noisy-or), everything decays (half-life in steps), counter-evidence dismisses. Tested.
- `Thresholds`: per-label thresholds; transparent rule: precision < 0.3 over >= 8 firings raises one step, precision > 0.7 with recorded misses lowers one step, clamped [0.2, 0.9];
  pinned classes never move (the format-conformance class is pinned). Never touches obligations, authorization, or weights.
- `BudgetNode`: hierarchical; every descendant charge lands on all ancestors; a review reserve only review/interrupt work may draw; depth capped (RecursionError, OverBudget). Tested.
- `Executive`: cheapest adequate action first (retrieve < check < challenge < independent_review < escalate_model); 'continue' is an explicit decision (no signal, or budget cannot cover it);
  after everything recommended was tried and the signal is still hot it asks a human once, then stops spending. Tested.
- `OutcomeLog` (verifier-written rows: true_positive / false_alarm / missed, with cost) and `summary()` feeding `Thresholds.adapt`.
- Memory/associative/procedural/inhibition mapped to what already exists or is deterministic: working memory = the append-only conversation + deltas; long-term = the content-addressed chunk store;
  associative = BM25 + one-hop id links + working-set terms (existing); inhibition = the finish gate (completion is held at most once) and the existing nudge/forced-advance limits;
  procedural memory and metacognition are NOT implemented (stated, not faked).
- Detectors: `obligation_untouched` (a normative sentence in the history names an existing repo file; code changed; that file did not), `template_nonconformance` (the file changed but no added
  line fits the format the obligation quotes, e.g. `- [module] description (REF)` where REF must be a record id), `repeated_failure`, `resource_anomaly`, `unjustified_confidence`,
  `objective_drift`, `strategy_shift`, `evidence_disagreement`. Only the first two are integrated and replay-validated; the others are unit-tested on synthetic events only.
- Integration (`--interrupts` on incremental mode): when the worker calls the last `step_done`, detectors run once; if a signal is hot the result is "BEFORE YOU FINISH: records state requirements
  your changes may not satisfy: ..." and the worker may call `step_done` again unchanged. The hold happens at most once per run. Deeper actions are decided and recorded in `stats["interrupts"]` but not executed.

## 3. Free validation (MEASURED offline on recorded runs, no model calls)
Replayed on the 90 recorded runs that kept their work trees (Experiment 3 main, its catalog follow-up, corrected due_dates). Ground truth is the hidden check's F9/F7/F11 tags (independent of the detectors).
- Detection: 21 of 22 runs with a violated required-file rule were flagged (top-1 18, top-3 21). On the incremental arm, which failed 12 of 12 on exactly this: 12/12 flagged. Delivery cost about 90 tokens.
- The one miss: a long-context run whose changelog line conformed to the format but failed the check's content test (the line must mention the change). Format detectors cannot see content.
- False alarms, untrained: 201 of 228 delivered signals (fixed threshold 0.5), almost all "settings.json was not changed" from an unrelated normative sentence. The same stream with transparent adaptive
  thresholds: 41 delivered, 27 true, 14 false, still 1 missed; delivery tokens 6,860 -> 1,379 over 90 runs (about 15 per run); alarmed runs with no true problem 62 -> 6. The format class stayed pinned.
- MODELED upper bound only (not measured): a delivered record could lift the incremental arm from 1/12 toward 9/12 (its non-F9 failures are G-rule/use failures that this detector does not touch),
  for roughly one extra model turn (about 15-25k mostly-cached input tokens, under 10% of that arm's tokens). The worker has not seen the interrupt; this must be measured.
- CAUTION: the template detector and the "maintenance wording" filter were written after I had seen these failures and the noise. These numbers are a development-set result and optimistic.
  The honest test is unseen tasks, below. Unit tests: 13 for primitives and the in-run hook (hold once; no hold when the entry is present and conforming; priors silence a noisy label; flag off changes nothing).

## 4. Proposed paid experiment (NOT run; needs your approval and a cap)
Question: does event-triggered attention recover quality at a small fraction of supervision cost, versus equal-budget alternatives? Arms (same worker, model and tools; equal aggregate token budget where possible):
A single agent (incremental mode) | B A plus equivalent extra reasoning (one self-review turn with F's mean overhead tokens) | C continuous review (cheap reviewer after every tool call) |
D periodic review (reviewer at each group boundary) | E deterministic interrupts only (built) | F E + adaptive thresholds learned from an outcome log + independent cheap-model review only for signals that
survive E's deterministic action, under a hierarchical budget (reserve 5%, depth 2).
Tasks: 9 unseen tasks in 3 domains outside ledgerkit (data-pipeline config, text/CSV transformation, scheduling logic), each an injected situation: correct worker; confidently wrong; overlooked mandatory
constraint; misleading experiment result; cheap deterministic check resolves; extra context resolves; independent reasoning resolves; unnecessary-interrupt bait; stopping is correct. Hidden checks plus an
interrupt log scored by the verifier (not the worker). Measures: verified success, errors caught/missed, false alarms, unnecessary interruptions, recovery from wrong strategy, total tokens, USD per verified success,
latency, human interventions, supervisor overhead, including the cost of detectors.
Cost estimate (MODELED from Experiment 3 per-run costs, about $0.01-0.02 for incremental runs, reviewers a few cents more): 6 arms x 9 tasks x 3 reps = 162 runs, about $4-6 incl. smoke. Proposed cap $5. Authoring the
tasks and checks is free work I can do first, with the same fixture/mutation validation as before. Nothing is spent until you say yes.

## 5. Decision needed
Approve (or change) the cap for the paid comparison; otherwise I can extend the free work: author and validate the 9 unseen tasks and a fault-injection harness that exercises the detectors without any model calls.


## Unified architecture and Experiment 4 (added)
One system, not two. Interrupts (`interrupts.py` detectors, accumulator, adaptive thresholds) decide WHEN more intelligence may be needed. The `Allocator` decides WHAT reasoning, WHO performs it
(code / cheap tier / stronger tier), WHAT context it gets (task, changed files, selected records, signal evidence; never the worker's reasoning) and HOW MUCH (hierarchical `BudgetNode` with a review reserve).
`_Supervisor` in `bounded.py` runs six policies (`--supervise none|self|continuous|periodic|event|adaptive`) and logs verifier truth before each intervention, so benefit is measured, not assumed.
Result: `docs/research/EXP4_RESULT.md`. Summary: no policy beat the unsupervised worker (ceiling effect); adaptive allocation cost 2.7x per verified success; zero recoveries; the decoy false alarms were not learned away in five rounds.
