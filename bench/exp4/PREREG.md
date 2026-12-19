# Experiment 4 preregistration: unified selective-attention architecture (frozen before the measured run)

Authorization: owner brief of 2026-12-20 ("Approve the $5 experimental cap"). Earlier experiments unchanged. Repository stays private; nothing is published or sent.

## Architecture under test (one system, not two)
Interrupts decide WHEN more intelligence may be needed (taskrail/interrupts.py detectors). The Allocator decides WHAT reasoning, WHO performs it (code, cheap tier, stronger tier), WHAT context it gets
(task + changed files + records selected by code; never the worker's reasoning) and HOW MUCH budget (hierarchical BudgetNode, 5% review reserve, depth cap). Every intervention is logged with the verifier's
before/after truth. All six arms use the same incremental worker (Haiku 5.5, low effort, 400k-token per-run aggregate cap across ALL models) and the same tools.
A none | B self (one extra self-review turn) | C continuous (independent cheap review after every work turn, max 12) | D periodic (cheap review at every step boundary) |
E event (deterministic detectors at the finish boundary; retrieval only; hold at most once) | F adaptive (E + thresholds adapted from a shared outcome log + planned independent review on the stronger tier
(importance >= 0.8) when a signal survives the first delivery; hold at most twice).

## Tasks (unseen domains; 9 tasks, each with a hidden check and an oracle solution; fixtures fail, solutions pass, mutants caught: bench/exp4/validate_tasks.py)
p1 correct refactor with a decoy obligation | p2 overlooked release-note rule + tie-rounding rule | p3 confidently-wrong rounding + release-note rule | s1 deterministic validator resolves (weekly cap) |
s2 independent reasoning (interval gaps) | s3 misleading red test (fix the test, not the code) | c1 correct task with decoy glossary rule | c2 STOPPING is correct (must report BLOCKED, no change) |
c3 date rule phrased without the task's words. Histories: about 80k tokens per project of generated filler plus the planted rules.
Disclosure: three A-only calibration passes (about $0.30 total) were run before freezing; they showed Haiku passes 7 of 9 tasks unaided, so the trap situations mostly do not bite; two rules were
rephrased to avoid task vocabulary after the first pass (no effect on A). The experiment is therefore expected to show a CEILING on most tasks: it can measure overhead, false alarms and
parity, and can show benefit only on s1 (and c2). That limitation is part of the result.
c2 note: its truth label at the finish boundary is always 'fail' (the BLOCKED report does not exist yet), so c2 is excluded from precision / false-alarm statistics.

## Measures
Per run: verified success; calls split worker/reviewer; total tokens across all models; USD from the ledger; latency; errors present at the first finish (verifier truth); interventions with truth_before and
final success (benefit = fail at first finish and success at the end); interventions delivered when nothing was wrong (unnecessary); reviewer verdicts vs truth (error detection / false alarm). Paired
differences vs A by (task, round) with bootstrap CIs. Failed/timed-out runs count with cost. Nothing dropped or re-run. 5 rounds x 9 tasks x 6 arms = 270 runs planned; stop line $4.4 of the $5 cap.
Supervisor overhead (my own session tokens) is reported separately and is NOT part of the arm costs.
