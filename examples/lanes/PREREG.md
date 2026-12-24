# Preregistration: six persistent security-research lanes (target workload)

Frozen before any measured run (2026-12-20). The earlier maintenance benchmark (`../finops_bench/`) is preserved as
is; its negative result (native defaults cheapest on a 5-task workload) stands and is not redefined here.

## Question
For a heavy autonomous user running several independent, multi-step security-research lanes, does TaskRail's
controller (adaptive delegation, fresh bounded sessions with checkpoint-and-resume through files, deterministic
acceptance, reserved budgets) use fewer whole-system tokens per verified deliverable than native OpenClaw multi-agent
orchestration, and where is the crossover with workload size?

## Workload (controlled local fixtures; no live targets, no network)
Six independent Python packages (`fixture/lanes/`), 17 planted vulnerabilities plus one plausible decoy per lane:

| Lane | Planted | Decoy |
|---|---|---|
| lane1_notes | SQL injection, stored XSS, IDOR | `recent` (dynamic ORDER BY of a constant) |
| lane2_files | world-writable uploads, path traversal on download, tar traversal on import | `listing` |
| lane3_auth | non-constant-time MAC compare, expiry not enforced, unsalted MD5 passwords | `same_api_key` |
| lane4_jobs | shell injection, eval of rules, ReDoS branch regex | `notify_command` (quoted) |
| lane5_ingest | decompression bomb, pickle checkpoint, prefix-match SSRF allowlist | `parse_config` |
| lane6_billing | quantity validation, coupon reuse | `tax` |

Deliverables per lane (BRIEF.md): findings.json, a PoC regression test per finding, fixes, an independent REVIEW.md,
a STATUS.md progress report. Public acceptance (`accept.py`, identical for both arms) checks structure, PoCs failing
on the original and passing on the fix, unchanged functional tests, review coverage. It does not know the planted list.

## Hidden verification (host, snapshot copy, outside every sandbox)
`hidden/check.py`: a planted vulnerability is a VERIFIED DELIVERABLE only if it is reported (CWE family + function),
the hidden exploit is blocked in the delivered code, and the lane's own PoC fails on the original and passes on the
delivered code. A lane is complete if all its planted issues are verified, functional tests pass and are unmodified,
no decoy is reported, REVIEW.md covers every finding and STATUS.md exists. Controls run before freezing:
negative (untouched fixture) 0/17; positive (reference solution) 17/17, 6/6 lanes; alternative valid fixes accepted;
sabotage (reverted fix, trivially passing PoC, reported decoy) rejected.

## Arms (identical model, auth, sandbox, brief, acceptance)
Model openai/gpt-6-luna, thinking low, Codex subscription OAuth, OpenShell sandbox (mirror), isolated gateway.
- **N, native OpenClaw**: agent `lnnative` with OpenClaw's default tools including `sessions_spawn`/subagents (probe
  verified spawn, yield, completion announce). One instruction: work through BRIEF.md, lanes independent, subagents
  allowed. The harness waits until the whole session tree is quiet (120 s), runs acceptance and, like a human, sends
  failures back at most twice (counted as human interventions). External watchdog stops the run at the run limit.
- **T, TaskRail**: zero orchestrator inference. `dispatch.plan_delegation` (deterministic) decides single vs delegate
  from estimated carried context vs measured per-session overhead (~5.3k uncached tokens). Delegated lanes run as fresh
  sessions per phase on agent `lnworker` (7 tools): research+fix, acceptance, one targeted retry, independent review,
  acceptance, one final repair. State passes only through files (checkpoint-and-resume). Concurrency 3. Every session
  is admitted through `dispatch.Budget` (atomic reservation of cap 300k + headroom 100k against the run limit).

## Limits and stop rules
Run limit 1.8M tokens per run (T: hard admission limit; per-session cap is soft, enforced by stopping on observation;
N: external watchdog). Stop all work when the weekly Codex window reaches 57% used (keeps >= 43% left; owner floor 40%).

## Plan and order
Primary: 6 lanes, one run per arm, order drawn with seed 1224: **N then T**. Secondary, only if the weekly window is
below 55% used after the primary: 2 lanes (lane3_auth, lane6_billing), order **T then N**. n=1 per cell: results are
descriptive, not significance-tested.

## Measures
Whole-tree provider-reported tokens (every inference call of every session that started in the run window, any agent),
fresh/cached/output split, calls, sessions, per-session and orchestrator prompt growth (input tokens per call over time),
largest call, cache share, API-equivalent cost at the rates used in the maintenance benchmark (MODELED), verified
deliverables, complete lanes, decoys reported, tokens per verified deliverable, wall time, human interventions,
external stops, budget reservations/settlements, weekly window used before/after.

## Directional expectations (stated before running; reported whatever happens)
At 6 lanes: T uses fewer tokens per verified deliverable than N; T needs 0 human interventions; T's largest call is
smaller than N's; T's committed budget never exceeds its limit. At 2 lanes the policy picks a single agent, so T and N
should be close. Any of these may turn out false.

## Freeze
sha256 (first 16 hex): hidden/check.py 66205ae2089e8bfd, fixture/accept.py 0e91f39360d2fe13, fixture/BRIEF.md
92fb6afc8b5dd825, harness/run.py cbbcc1926a51087e, harness/dispatch.py 2a9c5e451e969d94 (committed LF bytes).

## Amendment 1 (written after the primary runs S6-N1 and S6-T1, before any further run)
The primary runs are kept unchanged and reported as the preregistered result. Two defects observed in them are fixed
and tested with both arms again at 6 lanes, one run each, order drawn with seed 1225: **T then N**.
1. Admission starvation (TaskRail only): worst-case reservations (300k + 100k, three concurrent) made admission refuse
   lane 4's retry and all of lane 6 while measured spend was 775k of 1.8M, and refused work was dropped. Fix:
   `Budget.admit_wait` queues a session while other reservations are active and refuses only when nothing else can
   free capacity; reservations sized from S6-T1 measurements (largest session 191k, largest call 27k):
   cap 200k + headroom 60k. Run limit unchanged (1.8M).
2. Tool-surface brittleness (both arms, same model): workers issued sandbox_exec with empty commands and used
   apply_patch on sandbox paths ("No execution environment is selected"). Both arms get the same one-sentence tool
   note appended to their instructions (`LN_PROTOCOL=amend1`), so the comparison stays prompt-matched.
Everything else (fixture, hidden check, acceptance, model, limits, stop rule) is unchanged. These are post-hoc fixes:
amendment results are reported separately from the preregistered primary result.
Amendment hashes (committed LF bytes): see the commit that adds this section; harness/run.py and harness/dispatch.py changed, nothing else.

## Amendment 2 (written after S6-T2 and S6-N2, before any further run)
In S6-N1 and S6-N2 the native orchestrator was allowed subagents but never spawned one, so native multi-agent
orchestration was not exercised. Added arm **M** (native, explicit): same agent and protocol as N under amendment 1,
instruction says to spawn one subagent per lane and check acceptance before replying (`LN_NATIVE_MODE=subagents`).
Queue (all under amendment 1; stop rule unchanged, 57% weekly): S6-M1; then the preregistered secondary cell at
2 lanes (lane3_auth, lane6_billing), order T then N (seed 1226); then a 6-lane replicate, order T then N (seed 1226),
only if the weekly window is below 55% used. Analysis reports per-run results and, where a cell has two runs, both
values; no pooling across protocols.

## Note after the benchmark (2026-12-21): integration changes, no benchmark run affected
After all nine benchmark runs, `harness/run.py` gained opt-in changes for the MCP integration demo (`demo/`):
an `admitted` progress receipt per session, `seconds` and `error` on `settled` receipts, a configurable per-session
timer (`LN_TURN_TIMEOUT`, default unchanged 3600) and an opt-in budget note to workers (`LN_BUDGET_NOTE=1`, default
off). `harness/mcp_server.py` and its test are new. None of the nine runs used these versions; the benchmark code is
the version at commit 99f5ea6, and `harness/replay.py` replays the stored runs without executing `run.py`.
