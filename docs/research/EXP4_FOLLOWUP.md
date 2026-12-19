# Experiment 4 follow-up: why no warranted intervention recovered

Status: investigation of the preserved Exp4 data (`bench/results/2026-12-21-exp4/`). No new paid runs. Exp4 stays a negative result and the unified allocation architecture
stays **experimental, not default**. Evidence labels: MEASURED (from the raw data), INFERENCE (my reading), NOT VERIFIED.

## Correction first
`docs/research/EXP4_RESULT.md` first said "0 recoveries across 24 warranted interventions". The raw data gives **36** warranted interventions outside c2 (35 on s1, 1 on p3); 46 with c2.
The 24 was my miscount; the result document is corrected. Zero recoveries stands.

## What the 36 were (MEASURED)
* s1_no_overlap: 35 (B 5, D 5, E 5, F 20), in 21 runs. Every one of those runs ended with the same failing check tag H2 (validator over the 40 h cap).
* p3_percent: 1 (B_self, round 2): a generic self-review prompt; the run kept failing H4.
* No intervention ever preceded a fail-to-pass transition (`truth_at_finish` stays false after every hold in every s1 run).

## Why no recovery (MEASURED + INFERENCE)
1. **The s1 failures were not recoverable inside the rules (task defect).** s1's check requires the validator to exit 0, which needs a weekly-cap rule in `build()`. The ticket is
   overlap-only and ADR-004 (a decoy I added during calibration) forbids hand-editing `config/requests.json`. The worker was told the true cause and chose to stop and escalate
   (read in the run tail). The harness scores escalation as failure, so *recovery was impossible by construction* and the correct behaviour was mis-scored.
2. **The p3 self-review case carries no information.** A generic "re-read the requirements" turn cannot recover a missed rule. This is what B tests; it is consistent with B's flat result.
3. **Everywhere else there was nothing to recover**: the worker already passed the other seven tasks unaided (ceiling).
4. **Instrumentation gaps hid the rest.** The harness had no category for correct escalation, did not preserve raw reviewer verdicts (only their length), and had no label for C's
   mid-task reviews. Reviewer catch/false-alarm figures in Exp4 are therefore approximations. (Fixed for next time: verdict text is now stored in `stats.json["interventions"][*]["verdict"]`.)

## The detector defects the investigation found (MEASURED)
Event-triggered signals in E (35 signal firings over 25 runs), by cause:

| signals | task | what it was | verdict |
|---|---|---|---|
| 5 | s1 | `command_failing` validator | true positive |
| 10 | s1, s2 | `obligation_untouched config/requests.json` | **detector bug**: ADR-004 says developers *must not edit* the file; a prohibition was parsed as an obligation to maintain it |
| 10 | s2, s3 | `command_failing` validator | the fixture itself violates ADR-001 (the roster already exceeds the 40 h cap), but those tasks' checks ignore it: **task inconsistency** |
| 10 | p1, c1 | decoy obligations (RELEASE_NOTES, glossary) | designed false alarms |

So only 5 of 35 firings (14%) were a correct signal for the actual failure cause. Two causes were my errors: the prohibition parse and fixtures that contradict their own
repository rules. Neither says anything about whether interrupts help.

Fixed now (tested, `tests/test_interrupts.py`): a sentence containing a prohibition ("must not edit", "do not", "read-only", ...) is recorded as `Obligation.forbid=True`, never
as an obligation to touch the file, and a new detector `prohibited_changed` fires when a forbidden file IS edited. **Disclosure:** this fix was developed on the seen Exp4 data, so
it must be judged on new tasks only. Not fixed, by design: whether a failing command is a regression or a pre-existing failure is not decidable from the text alone; the next
experiment makes fixtures consistent with their own rules instead.

## The p3 anomaly stays open (INFERENCE, NOT VERIFIED)
C, D, E, F went 20/20 on p3 while A and B went 7/10. E and F raised no signal there, so their worker context was identical to A's. Post hoc, uncorrected for nine tasks,
the split has one-sided p of about 0.03. It is either chance or a side effect of attaching a supervisor object to the loop (A and B had none). The next experiment adds an
**instrumented-but-inert arm** (supervisor attached, labels recorded, no action) to separate the two.

## Measured cost of Exp4 (resource accounting, 2026-12-19; `taskrail resources`)
| item | actual cash | API-equivalent (reference) | tokens | quality |
|---|---|---|---|---|
| Exp4 main run (270 runs) | $2.58 | $2.58 (metered: the invoice is the reference) | 67.0M | calculated from the router ledger |
| calibration and smoke passes | $0.35 | $0.35 | 10.7M | calculated |
| **Exp4 total, all runs** | **$2.93** | $2.93 | 77.7M | calculated |
| Orchestration overhead (this supervising session, subagents included) | **$0.00 marginal** (Claude Code subscription) | $52.61 | 200.07M | observed tokens; reference priced per model from a dated table |

The experiment's cash cost is only the metered Haiku/Sonnet calls. The supervising session's tokens are not part of any arm's cost but are about 2.6 times the experiment's
processed tokens; they cost nothing at the margin on the subscription, which is the economic point of keeping them on that lane. The earlier `usage.py` figure for the session
($146.92) priced every token at Opus rates; the per-model figure above supersedes it. NOT MEASURED: the Claude allowance percentage (the provider exposes no local telemetry);
a user-reported figure of "under 20% of the weekly allowance" is carried as a `reported` bound.

## What changes for the next experiment
See `docs/research/EXP5_PROPOSAL.md` (awaiting approval; nothing launched).
