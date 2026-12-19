# Experiment 4: the unified selective-attention architecture (six supervision policies)

Frozen design: `bench/exp4/PREREG.md`. Raw data: `bench/results/2026-12-21-exp4/` (270 runs, per-run stats, freeze file with hashes). Analysis: `bench/exp4_report.py`.
Spend: **$2.58 of the $5 cap** (main run), about $0.33 more in calibration and smoke passes, all under the same cap. Labels: MEASURED unless marked.

## Headline (read this first)
1. **No supervision policy demonstrably improved verified success over the unsupervised worker.** All paired 95% CIs for success difference vs A include zero or touch it at exactly 0.000 (B +0.067 [0.000, 0.156]; E +0.044 [0.000, 0.111]).
2. **The experiment mostly hit a ceiling.** Haiku 5.5 solved 7 of 9 tasks 5/5 unaided. There was almost no failure to recover from, so benefit could hardly be measured. This was predicted in the preregistration; it is a limitation of the experiment, not evidence the architecture works.
3. **Not one intervention turned a failing run into a passing one** (0 recoveries across 36 warranted interventions outside c2: 35 on s1, 1 on p3). Warranted = the hidden verifier saw a failure at that moment. *Correction (2026-12-19): an earlier version of this line said 24; the table below and the raw data give 36.*
4. **Independent review was expensive and bought nothing here.** USD per verified success vs A ($0.0080): B 0.0082, E 0.0085, D 0.0109, C 0.0119, **F 0.0217 (2.7x)**. F's cost is the stronger-tier (Sonnet 5.5) reviewer being called on false alarms.
5. **Cheap deterministic interrupts (E) were nearly free** (+$0.0007/run, +1.4 calls) but also bought nothing measurable.

## Per arm (45 runs each; success 95% Wilson CI)
| arm | success | USD/run | USD/success | tokens/run (all models) | review tokens/run | median latency s |
|---|---|---|---|---|---|---|
| A none | 36/45 (66-89%) | 0.0064 | 0.0080 | 183,533 | 0 | 27 |
| B self-review | 39/45 (74-94%) | 0.0071 | 0.0082 | 231,858 | 0 | 30 |
| C continuous | 37/45 (69-91%) | 0.0098 | 0.0119 | 212,095 | 20,692 | 47 |
| D periodic | 37/45 (69-91%) | 0.0089 | 0.0109 | 220,418 | 14,424 | 40 |
| E event | 38/45 (71-92%) | 0.0072 | 0.0085 | 224,997 | 0 | 30 |
| F adaptive | 37/45 (69-91%) | 0.0178 | 0.0217 | 227,582 | 3,476 | 31 |

Sensitivity (computed after the fact, labelled as such): excluding s1 (below): A 36/40, B 39/40, C 37/40, D 37/40, E 38/40, F 37/40; excluding s1 and c2: A 33/35, all others 34-35/35. Same picture.

## Where the differences came from (so nobody over-reads the table)
- **p3 (confidently wrong rounding)**: A 3/5, B 4/5, and C, D, E, F 20/20. E and F raised *no signal* on p3, so their worker saw exactly what A's saw; an intervention cannot explain their result. The three failures all fell in the two arms with no supervisor object attached to the loop or only a generic self-review prompt (Fisher, post hoc, uncorrected for nine tasks: one-sided p of about 0.03). This is UNEXPLAINED: it is either chance or an unidentified side effect of attaching the supervisor, which the next experiment controls for with an instrumented-but-inert arm. It accounts for essentially all of B's and E's nominal +0.04-0.07 success difference and is not evidence that supervision fixed confident errors. The deterministic detectors cannot see a confidently wrong value; that stays an open weakness (a reviewer could, but C/D/F did not need to act: no failure was left to catch).
- **c2 (stopping is correct)**: B 5/5, A 3/5, E 3/5, C/D/F 2/5. n=5; Fisher tests are not significant, but the direction is that independent reviewers did *not* help the worker stop and may have pushed it toward doing the forbidden relaxation. NOT explained; worth its own test.
- **s1 (0/30 in every arm) is an ill-posed task, my design error.** ADR-001 demands the validator exit 0, ADR-004 forbids hand-editing `requests.json`, and the ticket is overlap-only. The run inspected (F, round 0) was told by the interrupts that the validator failed (48h vs the 40h cap), reasoned that enforcing the cap was out of ticket scope, refused to edit the exports, and escalated to a human. That is defensible behavior that the hidden check scores as failure. I kept s1 in the primary results and did not change or re-run it. The ADR-004 decoy was added during calibration (disclosed), which made the conflict worse; s1 already failed in calibration.

## Detection and false alarms
- Truth at the first finish (verifier, c2 excluded): errors present in 7 (A), 6, 5, 5, 5, 5 runs. All were s1.
- E: hot signals in 25 of 40 runs; 5 warranted, **20 unnecessary**. The unnecessary ones are the designed decoys (p1 RELEASE_NOTES, c1 glossary: a repo file named in an old record that a correct change need not touch) plus `command_failing` on s2/s3 baselines. These fire in 100% of the correct runs, so precision was 20% and the detectors do not discriminate a decoy from a real obligation.
- F: 64 interventions, 20 warranted, 44 unnecessary. **Adaptive thresholds never learned to suppress the decoys within the experiment**: each round's six arms and the nine tasks run in parallel, outcome-log priors only reach min_n=4 in the last rounds, and the pinned classes (`command_failing`) never adapt. Not evidence that the learning rule fails in general; evidence that 5 rounds is too short to test it.
- Reviewer verdicts at the finish boundary (flag = reply over 40 characters; APPROXIMATION, raw verdicts not stored): D caught 5, false-alarmed 16, missed 0; F caught 10, false-alarmed 22, missed 0. A reviewer that flags nearly everything has no discriminating value.
- C has no per-call truth labels (mid-task, tests are not meaningful), so its false-alarm rate is NOT MEASURED.

## What this does and does not show
- INFERENCE, supported: on tasks a cheap model already solves, supervision is pure overhead; the cheapest policies (B, E) are near-free and the strongest (F) costs about 2.7x per success. "Selective allocation" only pays if it is selective, and with these detectors on these tasks it was not.
- NOT VERIFIED: that the architecture helps when the worker actually fails. No condition here produced recoverable failures (s1 excepted, and it was ill-posed). The honest next experiment needs a worker/task pair at 40-70% unaided success, calibrated on a separate set before freezing, with s1 repaired as a clear single-obligation task.
- Disclosed weaknesses: uncalibrated difficulty (7 of 9 at ceiling); decoy tasks built to trigger my own detectors (so false-alarm counts are by construction, not natural rates); n=5 per cell; histories of 80k tokens of generated filler; detectors were developed on Exp3 data, tasks are new; one worker model; overlapping-round parallelism limits learning.
- Supervisor overhead (this session's own tokens) is not in the arm costs and was not measured.

## Decision for the maintainer
Nothing in this result justifies enabling F by default. B (one self-review turn) and E (deterministic retrieval at the finish boundary) are cheap enough to leave as opt-in flags. Further paid work (a calibrated hard-task rerun) is yours to authorize; none is started.
