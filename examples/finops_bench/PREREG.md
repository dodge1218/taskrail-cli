# FinOps whole-workflow benchmark: preregistration (frozen 2026-12-21, before any comparative run)

**Question.** For one realistic multi-step maintenance job, how many provider-reported tokens, calls, seconds and human
interventions does each configuration spend per independently verified completed workflow?

**Fixed across arms.** Provider `openai` via one Codex subscription OAuth profile (one authentication source);
model `openai/gpt-6-luna`; thinking `low`; OpenClaw 2026.12.16 Codex harness; OpenShell 0.1.12 sandbox
(`mode: all`, `scope: session`, image `tr-openshell-assess:1`, same policy file, plugin `mode: mirror`);
workload = `fixture/` (work order `WORK_ORDER.md`, five tasks T1-T5 with dependencies); acceptance = `hidden/check.py`
(run on the host on a copy of the workspace; never inside the worker's sandbox or workspace).

**Arms.**
- **A Native OpenClaw defaults.** Agent `wlnative`: default tools (24) and bundled skills (27). One instruction; the
  agent works autonomously and may run the visible tests. The human then checks; if checks fail, the human sends
  the failing checks back (counted as a human intervention; at most 2).
- **B Optimized native OpenClaw.** Agent `wlopt`: same as A, but natively reduced inventory: `tools.profile: coding`
  with irrelevant tools denied (7 tools left: ls, read, edit, write, apply_patch, exec, process) and `skills: []`.
  Same human-check protocol as A. (OpenClaw session pruning applies to Anthropic-family routes; under the Codex
  harness Codex owns thread history and compaction, so no further native context option applies.)
- **C TaskRail bounded delegation + deterministic verification.** Agent `wlworker` (same reduced inventory as B).
  The work order is decomposed by code (numbered items, declared dependencies; no inference). One worker session per
  task with only its item, the rules and the names of verified dependencies. T1-T3 run concurrently, then T4, then T5.
  After each worker turn the hidden check for that task runs; on failure, one targeted retry with the failing check
  text. Budgets: 600k processed tokens per worker, 2.5M per run (checked between turns; a turn is not interrupted).
  The outcome report is generated from receipts without inference.
- **D TaskRail + per-turn context management.** Not run comparatively unless an activation test first shows that the
  supported context-engine boundary changes the Codex request payload (Codex owns thread history in this harness).

**Order and repeats.** A, B, C x 2 repeats, shuffled with seed 1222 (`bench.py plan 2 1222`). One pilot run of C
(`pilotC1`) was used only to shake out the harness; it is reported separately, not pooled.

**Measures.** Per call (Codex rollout `token_count`, provider-reported): input incl. cached, cached input,
cache_write_input_tokens (field present = provider-reported value; absent = unavailable), output, reasoning, total,
weekly used_percent. Per turn (OpenClaw JSON): usage, OpenClaw cost estimate (API-equivalent, MODELED), duration,
prompt/tool/skill sizes. Per run: wall time, calls, turns, retries, human interventions, budget stops, verification
seconds, verified completion (all of T1-T5 + integrity). Primary outcome: processed tokens per verified completed
workflow; failed runs' consumption is reported too. Cash expenditure is $0 by construction (subscription only).

**Benchmark usage cap.** Stop starting new runs when cumulative provider-reported processed tokens >= 1,500,000
or the weekly allowance shown by the provider has <= 45% left (owner requires >= 40% retained).

**Frozen file hashes (sha256, LF-normalized, first 16 hex).**
```
25b84d72475158f6 fixture\WORK_ORDER.md
f1f4ce2c8febea0f fixture/data/transactions_2026.csv (raw bytes as generated, CRLF; stored -text)
d1b79d8fd967987f fixture\ledgerkit\__init__.py
2f7d92381396e048 fixture\ledgerkit\export.py
75717cde2d06ec65 fixture\ledgerkit\parse.py
6813195c14d3a623 fixture\ledgerkit\report.py
2226f0e24ac46bb5 fixture\tests\test_basic.py
630eebb4fb5e6909 harness/bench.py   (as frozen and as run; see Portability correction below: now e39dcdbe43f4ed31)
116e768ebeed1179 hidden/check.py
4fe015efba330ea8 hidden/frozen.json
```

## Portability correction (2026-12-21, after all runs; owner-authorized, disclosed)
`harness/bench.py` as frozen (sha256 prefix 630eebb4fb5e6909, commit 42f7790) hard-coded the benchmark host's
absolute paths, including the host account name. One commit replaces those constants with environment-derived roots
(`FB_BASE`, default `~/tr-fb`; `FB_OC_ROOT`, default `~/tr-oc`) and changes nothing else. New sha256 prefix (LF):
e39dcdbe43f4ed31.

Evidence that this does not change the benchmark: on the benchmark host, loading both versions gives identical values
for every constant (paths, environment, agent names, instruction, budgets, attempts, timeouts), and the code after the
constants is byte-identical apart from `cwd`, which resolves to the same directory. No run used the corrected file.
`harness/replay.py` does not execute `bench.py`; offline replay of all stored runs was re-run after the change with
the same verdicts. The original frozen file is preserved privately by the owner with its full sha256; it also remains in
this repository's unpublished local history.

