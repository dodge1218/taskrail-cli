# FinOps whole-workflow benchmark: results (collected 2026-12-20/21)

Protocol: [PREREG.md](PREREG.md) (frozen before the comparative runs). Raw evidence: `runs/*.json` (every call and turn),
`finals/` (each run's final deliverables), `results/calls.csv`, `results/summary.json`, six figures in `results/`.
Replay everything offline with one command: `python examples/finops_bench/harness/replay.py` (no model, no network).

Evidence labels: **MEASURED** = provider-reported or recorded by the harness; **MODELED** = computed from rates;
**INFERENCE** = our reading of the evidence.

## Setup (identical across arms)

One provider and one authentication source (OpenAI Codex subscription OAuth, via OpenClaw 2026.12.16's Codex harness),
model `openai/gpt-6-luna`, thinking `low`, every agent tool call executed inside an OpenShell 0.1.12 sandbox (same
image and policy). Workload: a five-task maintenance release of a small Python package (parsing bug, path traversal
fix, new report, numeric reconciliation of a 6,007-row CSV, release notes), with dependencies (T4 needs T1+T3, T5
needs all). Acceptance: hidden checks run on the host on a copy of the workspace; positive control (reference
solution) passes all, negative control (untouched fixture) fails all; protected files are hash-checked.

## Main result (n = 3 runs per arm, all runs included, nothing discarded) MEASURED

| Arm | Verified workflows | Processed tokens per run, mean (SD) | **Tokens per verified workflow** | Calls per run | Wall time | Human interventions | False "done" claims |
|---|---|---|---|---|---|---|---|
| A native OpenClaw defaults | 3/3 | 85,483 (22,092) | **85,483** | 6.7 | 50 s | 0 | 0 of 3 |
| B native, reduced tools and skills | 2/3 | 148,094 (29,315) | **222,142** | 14.7 | 85 s | 4 | 4 of 5 |
| C TaskRail bounded workers + deterministic verification | 3/3 | 123,933 (7,235) | **123,933** | 20.3 | 78 s | 0 | 0 of 13 |

Processed tokens = input (fresh + cached) + output, summed over every inference call of the workflow (all workers,
retries and human-feedback turns). Provider-reported per-call sums equal OpenClaw's per-turn totals for all 9 runs.

**Honest reading (INFERENCE).**
- On this workload, **native OpenClaw with default settings was the cheapest** per verified workflow. TaskRail's
  bounded delegation used **45% more tokens** than A (123,933 vs 85,483). The workload is small enough that one agent
  finishes it in a single turn; splitting it into five workers pays the fixed per-session prompt five times.
- TaskRail was **44% cheaper than the natively optimized agent B** per verified workflow and needed **no human
  intervention**, while B needed 4 rounds of human feedback and still failed one run. B's agents claimed completion
  5 times; 4 of those claims were false (wrong changelog location, missing files). TaskRail's 13 worker "done" claims
  were all confirmed by the independent checks, and in a separate budget demo two workers that said "blocked" had in
  fact passed: verification corrects claims in both directions.
- TaskRail was the most **predictable** arm: SD 7k tokens and 5 s wall time vs 22k/9 s (A) and 29k/36 s (B).
- With n = 3 per arm these are small-sample results: the A vs C difference (85k vs 124k) is larger than the spread
  of either arm, but we do not claim statistical significance.

## Context per inference call (Figure 1) MEASURED

| Arm | First-call input (fixed prompt) | Largest single call |
|---|---|---|
| A | 11,063 tokens | 14,917 |
| B | 5,118 | 25,742 |
| C | 5,280 | 7,732 |

TaskRail's workers keep every call between 5.3k and 7.7k tokens because each starts a fresh session with only its own
task, the rules and the names of verified dependencies. Native sessions accumulate context; B's grew to 25.7k when it
had to fix its own mistakes after human feedback.

## Where the ~11k fixed input tokens per call come from MEASURED (OpenClaw systemPromptReport, Codex rollout)

| Component (default agent) | Size |
|---|---|
| Tool schemas: 24 tools | 21,126 chars; `sessions_spawn` alone 7,074, `sandbox_exec` 2,440, `github_publish` 1,436 |
| Skills block: 27 bundled skills | 7,075 chars of the 9,735-char OpenClaw system prompt |
| Codex harness developer instructions + thread policy + runtime context | about 6,700 chars (not configurable from OpenClaw) |

Denying 17 irrelevant tools and all skills for specialised agents (`tools.profile: coding` + `deny`, `skills: []`)
cut the first call from **11,032 to 5,087 tokens (-54%)** with exec, file and patch tools kept, and sandbox
permissions and verification unchanged. **But the smaller inventory did not make the native agent cheaper overall**
(arm B): two of three B runs went wrong and needed extra turns, and per-call context then grew. With only three runs
we cannot tell whether the reduced inventory caused the errors or the model was simply unlucky; the token cut per call
is solid, the effect on outcomes is not established.

## Task granularity and delegation overhead MEASURED + INFERENCE

Each new worker session pays an uncached fixed prompt (~5.3k fresh tokens) on its first call: C's fresh input averaged
27,906 tokens per workflow vs 14,499 for A. For five small tasks that overhead outweighs the benefit of bounded
context. INFERENCE: delegate only when a task is large enough (long tool loops, large intermediate outputs) that a
bounded context saves more than ~5k tokens; group small dependent tasks into one worker. We did not run a coarser
grouping, because that would have been tuned on these results.

## Cache telemetry MEASURED

- Every call carries the provider field `cache_write_input_tokens`; its value was **0 on every call**. This is a
  provider-reported zero, not missing telemetry. Cached input reads are reported per call.
- Share of input served from cache: A 83%, B 89%, C 77% (C's fresh sessions start uncached).
- OpenClaw's own `cacheWrite: 0` per turn agrees with the provider field.

## Cost and subscription use (kept separate)

- **Actual cash expenditure: $0.** All inference used an existing subscription; no API key, no paid fallback.
- **API-equivalent cost per verified workflow (MODELED):** A $0.0031, B $0.0062, C $0.0051. Rates are the ones
  OpenClaw 2026.12.16 applies to `gpt-6-luna` in its own estimates ($0.10 input, $0.01 cached input, $0.50 output
  per 1M tokens), not an official OpenAI price list.
- **Subscription consumption:** the provider's weekly `used_percent` read 52.0 on every call of every run. It has 1%
  resolution and the account is shared with other work, so **no effect on five-hour or weekly limits is claimed**.
- Total benchmark consumption (provider-reported): 1,086,416 tokens for the 9 comparative runs, plus about 0.45M for
  the pilot, the context-engine test, the budget demo and setup probes; under the 1.5M preregistered cap for the
  comparative runs. Weekly allowance left at the end: 48% (owner floor 40%).

## Arm D: per-turn context management (not run comparatively) MEASURED

The preregistration ran arm D only if a context engine could change the Codex request payload. Test
(`results/ctx_activation/`):
- TaskRail's minimal context engine (`ctxengine/`, deterministic, no inference, reversible archive, cache-aware fold
  rule) loads in OpenClaw's `contextEngine` slot and runs `assemble()` before every turn. On turn 3 it folded
  32,864 chars of old tool output to 891 chars in OpenClaw's view of the transcript.
- What reaches the model under the Codex harness: the assembled view is **added** to the new user message as a quoted
  `conversation_context` block, while Codex keeps its own native thread history (including old tool output). The
  engine can therefore add context but cannot remove context the Codex thread already holds. The fold changed nothing
  in the request; per-turn input did not drop.
- Separately, Codex's code mode kept a large command output (800 CSV lines) inside its JavaScript sandbox and passed
  only the line count to the model: a native optimization that already avoids many large tool outputs.

**Conclusion:** at OpenClaw 2026.12.16's supported boundary, per-turn context reduction is not available for the Codex
harness. TaskRail's effective context control on this route is bounded delegation and filtered handoffs (Figure 1).
The engine is therefore **disabled** for the Codex route (`plugins.slots.contextEngine` set back to `legacy`).

**Follow-up on OpenClaw's built-in runtime (same model and OAuth, `agentRuntime.id: "openclaw"`)** MEASURED
(`results/ctx_openclaw_runtime/`). Here `assemble()` output is the request. Three-turn probe: turn 1 reads 600 CSV
lines (a 24,609-char tool result), turn 2 counts lines, turn 3 says "OK". The engine protects the first user message
and the current turn; older tool output is eligible.

| Session | Engine folded? | Turn 3 prompt (fresh + cached) | Turn 3 total |
|---|---|---|---|
| pi-on-1, pi-on-2 (engine loaded, fold rule never triggered) | no | ~14.5k | 14,593 / 14,611 |
| pi-on-3 (turn-scoped protection) | yes: 25,303 -> 1,042 chars | 474 + 3,568 = 4,042 | 4,047 |

The provider-reported turn-3 prompt fell by about 72%. Cost of the fold: the history after the system prompt no longer
matches the cached prefix once (cache read 3,568 instead of ~14k); later turns reuse the new, smaller prefix because
replays are byte-stable. Control caveat: the comparison sessions had the engine loaded but not folding, not the legacy
engine; n=1 each. So genuine per-turn compaction works on OpenClaw's own runtime and is unsupported under the Codex
harness. It was not used in the lanes benchmark (`../lanes/`), which uses the Codex harness for both arms.

## Runtime controls demonstrated

- **Sandbox enforcement** (OpenShell): every tool call of every arm ran as `uid=sandbox` in a sandbox with
  default-deny network; the earlier security demo (`examples/openshell_assessment/`) shows blocked egress and a
  blocked out-of-workspace write, with the sandbox-off negative control failing verification.
- **Targeted recovery:** pilot run `runs/pilotC1.json`: worker T2 replied "blocked", its check failed, one retry with
  the failing check text, then verified.
- **Budget stop** (`demos/budgetdemo.json`, budgets set deliberately too low): T4 was not started ("run budget
  exhausted before attempt"), T5 skipped (dependency not verified), the workflow ended unverified with receipts.
  **Limitation found:** budgets are checked between turns and the three concurrent workers all started before any
  spend was recorded, so the run spent 86,407 tokens against a 45,000 budget. Concurrent workers need a reservation
  before they start (TaskRail core's reserve-then-settle ledger does this; this benchmark harness does not use it yet).
- **Evidence outside worker reach:** checks and expected values live on the host, run on a snapshot copy; protected
  input files are hash-checked (no run modified them).

## Limits

Single small workload, single model, n = 3 per arm, one host. Orchestration in arm C is a deterministic decomposition
of a structured work order (zero orchestrator inference), not an LLM orchestrator. Human feedback in A/B is simulated
by the harness sending the failing checks. Results may not transfer to longer tasks, where bounded context matters more.
