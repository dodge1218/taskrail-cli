# One instruction, end to end: OpenClaw calls TaskRail over MCP

Contest-built integration (2026-12-21). OpenClaw 2026.12.16 (isolated profile), model `openai/gpt-6-luna` via the
existing Codex subscription, thinking low. The fixture is the controlled six-lane security workload from `../fixture`
(three lanes used here). No live systems were tested.

This is a demonstration, **not** an additional benchmark arm: n = 1 successful run plus one failed attempt, both kept.
Benchmark results (preregistered primary and amended follow-ups) are in `../RESULTS.md` and are unchanged.

## How it is wired

* `harness/mcp_server.py`: TaskRail lanes controller as a standard-library MCP server (stdio). Five tools:
  `taskrail_plan`, `taskrail_start`, `taskrail_status`, `taskrail_result`, `taskrail_stop`.
* OpenClaw config (isolated profile only): `mcp.servers.taskrail` (stdio command), plus an orchestrator agent `trorch`
  whose tools are `read`, `ls` and `taskrail__*`. Shell, edit, write and patch are denied, so it cannot do lane work itself.
  The sandbox tool policy needed `tools.sandbox.tools.alsoAllow: ["taskrail__*"]` before the MCP tools appeared.
* Workers are the same `lnworker` agent as the benchmark (7 tools, OpenShell sandbox, fresh session per task).

## The instruction (sent once; no follow-ups)

> Review lane3_auth, lane4_jobs and lane6_billing for security vulnerabilities and get them fixed, with proof and an
> independent review for each. Keep the whole job under 900k tokens. When it is done, tell me briefly what was
> verified, what needed recovery, and what it cost.

## What happened (run `TR-20261221-005301`; MEASURED from the files in this folder)

| Step | Evidence |
|---|---|
| Agent previewed the plan (no cost), chose budget 899,000 | `demo-2.orchestrator_transcript.json` |
| Decomposition: 3 independent lanes -> policy `delegate`; per lane research+fix -> check -> retry if failed -> independent review -> check -> repair if failed | `taskrail_plan` result in transcript |
| Budget split: orchestrator allowance 150,000 reserved first; each worker session reserves 260,000 (200,000 soft cap + 60,000 headroom), 900 s timer | ledger events 1-3 |
| Atomic admission: only two worker sessions fit at once (150k + 2 x 260k + 260k > 899k), so `lane3_auth` **waited in the admission queue** until lane4 settled; 0 refusals | `progress.jsonl` (lane3 admitted at 05:54:56 after lane4 review settled 05:54:51) |
| Execution: 7 worker sessions in OpenShell sandboxes (7 sandboxes created and deleted), 38-81 s each, none hit its cap or timer | `progress.jsonl`, run JSON `sandboxes_deleted` |
| Resource awareness during execution: the agent called `taskrail_status` 13 times; each call returned settled spend, outstanding reservations, unreserved budget and each running session's elapsed time vs. timer. Each worker's prompt also stated its reservation, cap, timer and the run's unreserved budget | transcript; `run.py` `LN_BUDGET_NOTE` |
| Independent verification: the controller (not the agent) ran acceptance after every session | `progress.jsonl` `accept` events |
| Targeted recovery: `lane6_billing` research failed acceptance ("PoC test does not pass on the fixed code"); only that lane got a retry session, which passed | `progress.jsonl` |
| Final deliverable + receipt: `taskrail_result`, then a 4-line answer to the user | `demo2.openclaw_cli_result.json` |

**Reconciled receipt**

| | Tokens | Modeled $ |
|---|---|---|
| Workers, ledger settlements (7 sessions) | 407,429 | |
| Workers, provider-reported (51 inference calls) | 407,429 (difference 0) | 0.0159 |
| Orchestrator, whole turn (20 calls; prompts up to 9.5k, 93% cached input) | 143,077 | 0.0027 |
| of which after `taskrail_start` (settled against its 150k allowance) | 114,841 | |
| of which before start (planning; **not** covered by a reservation) | 28,236 | |
| **Whole execution tree** | **550,506** | **0.0186** |
| Ledger committed at end / budget | 522,270 / 899,000 | |

Wall time 320 s for the user's single turn. Human interventions: 0. Codex weekly window: 54% before and after.
Modeled $ uses the same illustrative rates as the benchmark ($0.10 fresh / $0.01 cached / $0.50 output per 1M tokens;
not an official price). Actual cash cost was $0 (existing subscription).

**What "verified" means, and what was missed.** The agent told the user all three lanes were verified. That is true of
the findings it **reported** (each has a PoC that fails on the original and passes on the fix, tests pass, an
independent review covers it). The hidden checker shows it is not the whole picture: 6 of 8 planted issues verified,
0 decoys reported, but `L3-TIMING` (fixed, never reported or proved) and `L4-REDOS` (missed) were not found, so no lane
is complete. The result tool now states this limit explicitly in `what_verified_means` (changed after the run; the
transcript shows the earlier wording).

## Failed first attempt (run `TR-20261221-004454`; kept)

The agent started the run and polled status with `wait_seconds` up to 240. OpenClaw's per-tool-call watchdog is 90 s,
so a status call timed out; the MCP server was closed and the controller, started as its child, stopped with it. The
agent did **not** claim success: it reported that it could not confirm completion and gave the last known spend
(174,205 settled, 260,000 still reserved). The unsettled reservation stayed reserved, which is the safe direction.
Cost: 273,518 tokens (orchestrator 82,579, workers 190,939).

Fixes before the second attempt: status waits capped at 60 s; the controller is started fully detached (`setsid`) with
a pid file so it survives the MCP connection; `taskrail_stop` uses the pid file.

## Limits

* In the runs shown here all lanes worked in one workspace, so a worker could have changed another lane's files. Since then
  every parallel session gets a workspace of its own that holds only its lane; only that lane's folder is merged into the
  run's result, which no worker has as its workspace, and acceptance runs on the merged result. Changes to the check, the
  originals or another lane are recorded (`violations`), thrown away and never credited. Two runs at once stay apart.
  OpenClaw ties a workspace to an agent, so this needs one worker agent per parallel lane: add `lnworker2`, `lnworker3` to
  the profile as copies of `lnworker`, each with its own `workspace` (`<LN_BASE>/ws/<agent id>`), or name them in
  `LN_WORKERS`. With one worker agent the lanes take turns. When the policy chooses one session for all lanes, that session
  can change all of them: it is one worker. Tested with stand-in workers, not yet with live OpenClaw agents.
* Admission is a hard limit (atomic SQLite reservation before any worker starts). Spend inside a running session is a
  provider-side, soft limit: the controller observes each inference call and stops the session at its cap, and the
  60,000 headroom covers a call already in flight.
* Orchestrator calls made before `taskrail_start` are measured but not reserved.
* The controller still runs inside the gateway's service; a gateway restart stops it (reservations remain held).
* The orchestrator's polling is not free: about a quarter of this run's tokens (143k of 551k), mostly cached.
* One successful run. It shows the product path works; it is not evidence of a rate or a saving.
