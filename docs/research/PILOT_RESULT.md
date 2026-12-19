# Guarded execution: first paired pilot (frozen design, all runs reported)

Design: `bench/pilot/PREREG.md`, frozen at commit 05da9c2 (hashes in `bench/results/2026-12-18-guarded-pilot/freeze.json`).
Model: one model for every arm (claude-haiku-5-5 via the Anthropic API), 6 small coding tasks, 4 arms, 10 blocks, 240 runs.
Success = each task's own `check.py`, run by the harness. Spend: **$0.114 of the $3.00 cap** (router ledger, list price x provider usage).
Raw per-run rows: `bench/results/2026-12-18-guarded-pilot/results.jsonl`. Analysis script: `bench/pilot_report.py`.

| arm | success | calls | total tokens | USD | USD per success | tokens per success |
|---|---|---|---|---|---|---|
| native | 60/60 | 182 | 294,643 | 0.0270 | 0.00045 | 4,911 |
| guarded (run_plan) | 59/60 | 186 | 372,068 | 0.0300 | 0.00051 | 6,306 |
| evidence refs only | 60/60 | 181 | 293,397 | 0.0278 | 0.00046 | 4,890 |
| guarded + evidence | 60/60 | 183 | 362,456 | 0.0292 | 0.00049 | 6,041 |

## What it shows (MEASURED, this model and these tasks only)
- **No inference elimination.** Every arm needed about 3 model requests per task (182 / 186 / 181 / 183 total). The plan tool was used in
  14 of 60 guarded runs (15 plans, 2 rejected by validation, 1 halted; 12 requests nominally bypassed) but the model still issued its other requests, so total calls did not fall.
- **The layer costs tokens when it cannot save calls.** Offering `run_plan` adds a tool schema and a prompt sentence to every request:
  about +26% total tokens and +13% USD per verified success (guarded vs native). That is a real, measured cost of the mechanism.
- **Evidence references were neutral** here (-0.4% tokens): these tasks seldom repeat a large output.
- **Quality:** 1 failed run among 240 (guarded arm, `multi_bug`, edge case `truncate("abcdef", 3)`); 60 vs 59 successes is not a difference
  this pilot can resolve.
- **Why:** the model already batches work into parallel tool calls and `&&` chains, so a 3-request task has nothing left to eliminate.
  HarnessMM's reported gains were on a 4B-parameter model that is called after every tool result; transfer to frontier models is not shown,
  and on this evidence it is small for short tasks.

## What it does not show
Nothing about long tasks, weaker models, larger tool outputs, or contexts of 100k+ tokens, where one request costs far more than here.
The pilot validates the instrumentation (usage, ledger cost, certificates, independent checks, spend cap) and the safety layer, not efficacy.

## Mechanism validation (synthetic, no model)
A scripted one-command-per-turn stand-in needs 5 requests natively and 2 with a plan, ending in identical file state
(`tests/test_guarded.py::test_scripted_sequential_chain_native_vs_guarded_call_counts`). This proves the mechanism, not a saving.

## Corpus findings that shape the next experiment (own logs, MEASURED counts)
- Literal command reuse across sessions is nearly absent: of 16,739 distinct shell commands, 15 appear in 2 or more sessions; 0 of 10,182
  candidate shell-chain requests repeat a literal command pair seen in other sessions. A persistent decision bank (HarnessMM style) would find
  almost nothing to reuse in our workloads. Only per-task plans can apply.
- 32.7% of candidate chain requests match the most common successor command *shape* out of sample ($71.65 of $640): a weak necessary condition.
- This development session: 129M tokens over 696 requests (about 185k tokens per request), $38 API-equivalent. 64% of its tool requests were
  tool-only, but tool-behavior waste (repeats, oversized results) was about $0.6. The cost is context carried per request, not the count of
  model-to-tool boundaries.

## Consequence
The strongest hypothesis left standing is not "fewer boundaries" but **cheaper requests**: bounded-context nodes (fresh small context for mechanical
steps) and context that is incrementally updated instead of re-carried. That is not built. Draft design and budget: `bench/pilot/PREREG2_DRAFT.md`
(not approved, not run).
