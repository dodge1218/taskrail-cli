# OpenClaw and ContextClaw (optional)

TaskRail never imports or requires OpenClaw. This page says what exists upstream, what TaskRail adds, and what has and has not been demonstrated.

## Set up (one command)

TaskRail gives an OpenClaw agent bounded tasks: a token and time budget, and an acceptance check that TaskRail itself
runs. It reaches OpenClaw as an *MCP server* (a small program OpenClaw starts to give its agent extra tools). You do not
need to know MCP: one command does the setup.

```bash
git clone https://github.com/dodge1218/taskrail-cli taskrail && cd taskrail
python3 -m venv .venv && .venv/bin/pip install .          # Windows: .venv\Scripts\pip install .
.venv/bin/taskrail setup-openclaw --project /path/to/your-project --check "python3 -m pytest -q"     # Windows: .venv\Scripts\taskrail ...
```

`--project` is the folder TaskRail may work in; its records go in `<project>/.taskrail`. The command prints a plan and
asks `y/N` before it changes anything (`--yes` skips the question; without a terminal it changes nothing and exits 2).
It then:

1. tests `taskrail-mcp` in a temporary folder (no model, no network);
2. registers it with `openclaw mcp add taskrail --command <this install's taskrail-mcp> --cwd <project>`. OpenClaw starts a tool server with
   a few standard variables only, so a folder you moved with `TASKRAIL_AUTH_DIR`, `TASKRAIL_HOME`, `OPENCLAW_HOME`,
   `OPENCLAW_STATE_DIR` or `OPENCLAW_CONFIG_PATH` is passed with `--env`;
   It also gives this server a limit of 16 minutes for one call, because a worker runs inside the call;
3. records your permission for this project: TaskRail may start your own OpenClaw agent as the worker without asking each time, and run the
   checks you named with `--check`, up to 250,000 tokens and 45 minutes per task, for 90 days. `--ask-before-worker` asks before every start
   instead ([permissions](#permissions-what-taskrail-enforces));
4. copies the skill to your agent's workspace `skills/taskrail/` (asked from OpenClaw; `--workspace DIR` if it cannot be);
5. prints the snippet a sandboxed agent needs, and tells you what to type.

If OpenClaw's gateway is running, stop it before the first setup. OpenClaw 2026.12.16 tests a new tool server before it saves it, and
does that only while its gateway is stopped. Otherwise `openclaw mcp add` fails with "requires exclusive offline state ownership", and
`setup-openclaw` reports "OpenClaw refused to register the server" and records no permission. Stop the gateway, run the command
again, then start the gateway.

Apart from the permission in step 3 it does **not** approve tool calls for you, change provider logins, or change sandbox settings. If a server called
`taskrail` is already registered differently, it stops and shows how to replace it; it never overwrites silently. Other
options: `--agent ID`, `--openclaw "openclaw --profile work"`.

Then, in OpenClaw, type `/taskrail` and something like: *Use TaskRail: add input validation to `parse_order`. Budget
50,000 tokens and 10 minutes. Acceptance: `python -m pytest -q tests/test_orders.py`. Then make the proof and tell me the
verdict.* Manual steps and details: [integrations/openclaw/](../integrations/openclaw/README.md).

> **Availability.** `taskrail setup-openclaw` exists in this repository (TaskRail after 0.2.0). The published 0.2.0
> has neither this command nor the folder `integrations/openclaw/`: if `taskrail setup-openclaw` is an unknown command, your copy is too old for
> this page. The command was run against real OpenClaw 2026.12.16 on Windows and Linux on 23 December 2026: the
> server was registered, `--verify` ended with "Ready.", and agents then did tasks through it. Other OpenClaw versions are untested.

> **Update 2026-12-21.** On OpenClaw 2026.12.16 an agent calls the TaskRail MCP tools end to end, and a budgeted
> parallel-worker orchestrator runs over MCP ([examples/lanes/](../examples/lanes/)). The 2026.4.9 notes under
> "History" below are kept as they were.

## What OpenClaw already provides (checked 2026-12-20, secondhand docs plus local CLI help)

- An **MCP client registry**: `openclaw mcp set|list|show|unset` stores servers under `mcp.servers` in the OpenClaw config; configured MCP tools appear in the normal `coding` and `messaging` tool profiles and can be filtered per server (`toolFilter.include/exclude`) or denied (`tools.deny: ["bundle-mcp"]`).
- A **plugin SDK** (`register(api)` with hooks, routes, CLI commands and background services) and a plugin hub.
- Several community **budget / spend-cap plugins** (for example ClawGuard, AgentBill, ClawCap, Belay). TaskRail does not compete with them.
- **ContextClaw**: a context-management plugin whose v2 ledger records per-call estimates and provider **receipts** (actual tokens, cache tokens, cost kind, pricing snapshot).

Nothing found upstream offers independently executed acceptance checks, proof packets or approval gates, nor one resource report across runtimes. That is the gap TaskRail fills, so no upstream core change is proposed now.

## Three optional layers (smallest first)

1. **Tools: register `taskrail-mcp`** (no code, no plugin):
   `openclaw mcp set taskrail '{"command":"/path/to/venv/bin/taskrail-mcp"}'`
   Gives OpenClaw agents (after you allow a worker and checks with `taskrail authorize`) `taskrail_do` (a whole job in one call), the single tools `taskrail_new`, `taskrail_run`, `taskrail_proof`, `taskrail_gate` and the rest (see [MCP.md](MCP.md)); `approve` is not exposed. Use `toolFilter` to limit the tools if wanted.
2. **Accounting: ingest ContextClaw receipts** (read-only adapter, `taskrail/openclaw.py`):
   `taskrail resources ingest --contextclaw ~/.openclaw/contextclaw/ledger-v2.jsonl`
   Only `receipt` events with `actualUsageStatus == "available"` are counted; estimates never are. The source file is opened read-only. Mechanism comes from your `resources.json` account config, else subscription for CLI-login providers, metered when a billed amount is present, otherwise `unknown` (never guessed free). A call that also appears in a provider CLI transcript is not deduplicated automatically: ingest one source per account.
3. **Measurement: the Proof Lab standard** ([benchmarks/](../benchmarks/README.md)). Record OpenClaw runs with `taskrail-bench record` (same schema, `evidence_class: observational`); join to ContextClaw receipts by `runId`.

## ContextClaw and OpenClaw's extension points (reviewed 2026-12-20)

ContextClaw already uses the right extension point. Its manifest declares `kind: "context-engine"` and `plugin/index.js` calls `api.registerContextEngine('contextclaw', ...)`, implementing the documented context-engine lifecycle (`bootstrap`, `ingest`, `ingestBatch`, `assemble`, `compact`, `afterTurn`). Its context hygiene (classify content, bound older messages and tool output, cold-store the truncated part) happens inside `assemble`, which is exactly where OpenClaw's [context engine](https://docs.openclaw.ai/concepts/context-engine) slot (`plugins.slots.contextEngine`) puts it, and it is the slot selected on the reviewed host. It also reports through `api.on('llm_output')` and `api.registerStatusProvider`. **No rewrite or port is needed.** One upstream PR (a read-only `api.runtime.usage` cost helper for plugins) was closed without merge, so ContextClaw keeps its own pricing estimates; this does not affect TaskRail, which only reads the receipts.

## Comparison with existing OpenClaw plugins

| | what it does | overlap with TaskRail |
|---|---|---|
| Budget and spend plugins (ClawGuard, AgentBill, ClawCap, Belay, OpenClaw Cost, ...) | cap, meter or bill model spend inside OpenClaw | partial: TaskRail also has reserve-then-settle budgets, but across runtimes and tied to a task |
| Context engines (ContextClaw, lossless-claw, ...) | decide what goes into the model's context | none: TaskRail does not manage context windows; it only bounds what a delegated task is given |
| Firewall and guard plugins | allow or deny tool calls | none: TaskRail does not police tools |
| **TaskRail** | independently executed acceptance checks, proof packets, approval gates, one resource ledger across runtimes | not found in the plugins reviewed (secondhand listings, not a code audit) |

## Recommendation

A **documented MCP integration** plus the optional read-only ContextClaw ingest. Reasons: OpenClaw already ships an MCP client registry, so TaskRail needs no plugin code to be reachable; a standalone plugin would duplicate the MCP surface and add an OpenClaw-version coupling; and no gap in OpenClaw's core was found, so an upstream pull request is not justified. Revisit an upstream contribution only if a concrete limitation is hit (for example the `codex-cli` backend below not forwarding MCP servers).

## History: the 2026.4.9 demonstration

What follows is the earlier test on OpenClaw 2026.4.9, kept unchanged for the record. It predates the setup command above.

## End-to-end demonstration (one Linux host, prepaid subscription lane, $0 marginal cash)

What ran, in an **isolated** OpenClaw config and state directory (`OPENCLAW_CONFIG_PATH`, `OPENCLAW_STATE_DIR` pointing at a temporary directory; the live gateway, config and data were not touched, and the live config's modification time is unchanged):

1. OpenClaw 2026.4.9, `openclaw agent --local`, backend `codex-cli` (the Codex CLI on the owner's prepaid ChatGPT subscription), model `gpt-5.6-luna`. No API key and no metered provider.
2. The agent was given one message (a harmless task) and asked to run TaskRail through its own shell: `taskrail init`, `new` with an acceptance check, `context`, `run --adapter shell` (the worker writes `hello.txt`), `proof --check-acceptance --strict`, `status`. It was told not to run `approve` and not to write the file itself.
3. Result: `hello.txt` contained `hi`; TaskRail's proof packet recorded the acceptance check as passed; the agent reported the task id and proof path (wall time about 36 s).
4. Resource recording: `taskrail resources ingest --codex` read the Codex CLI's own transcripts for that window: **2 usage rows, 819 input, 558 output, 59,961 cached input tokens, mechanism `subscription`, marginal cash $0**. The credential file was never opened.
5. The completion receipt ([evidence](evidence/openclaw-e2e-receipt.json), built by [`examples/openclaw/completion_receipt.py`](../examples/openclaw/completion_receipt.py), not by the agent) re-ran the acceptance command itself, outside the agent and the worker, confirmed no approval had been recorded, joined the resource rows for the window, and stated `verdict: verified`.

**Not demonstrated, said plainly:**

- **The MCP tool path through OpenClaw.** `openclaw mcp set taskrail ...` was accepted, but this OpenClaw version's `codex-cli` backend did not forward the registered MCP server to the agent (the agent answered that no TaskRail tools were available), the embedded `openai-codex` provider rejected every model tried on a ChatGPT-subscription login, and the `claude-cli` lane was not logged in on that host. So the delegation above used the agent's shell and the TaskRail CLI, not MCP tool calls. MCP itself works (see [MCP.md](MCP.md), Claude Code and Codex), and registration works; end to end through OpenClaw it remains untested.
- The second host (OpenClaw 2026.7.1-2) was not used: a long-running scientific calculation is using it.
- One run, one task. This shows the pipeline works, not how reliable an agent is at following it.
- ContextClaw ingestion has been run against a real ledger in an isolated TaskRail home (31 receipts, source file unchanged) but was not part of this run.

## Status

| item | status |
|---|---|
| MCP registration accepted by OpenClaw 2026.4.9 | demonstrated, isolated config |
| OpenClaw agent delegating to TaskRail (CLI), independent acceptance, resources, verified receipt | **demonstrated once**, $0 marginal cash, see above |
| OpenClaw agent calling TaskRail through MCP tools | not demonstrated on 2026.4.9 (backend limitation above); **demonstrated on 2026.12.16** ([evidence](../integrations/openclaw/evidence/openclaw-taskrail-mcp-demo.json)) |
| Second host | not demonstrated |
| ContextClaw receipt ingestion | unit-tested; dry run on a real ledger |
| Upstream contribution | not justified; see Recommendation |

## Permissions: what TaskRail enforces

**One list, some yes, some no.** When a task needs more than you allowed, the agent asks once (`taskrail_permission`). TaskRail writes the numbered list from
the task itself: files, worker, each check, and other uses the agent names. You answer `all`, `none`, `1,3` or `all except 4`, and may add `for 30 days`
(otherwise it holds for this task only, for 7 days, also when the task was already verified). `all` leaves out what you refused before; type its number to allow it. A yes to
something already allowed changes nothing, unless you add a number of days. The agent goes on with the rest and reports what was left out.

- **Where you answer.** In the client's own prompt, if the client supports MCP elicitation, or in your terminal, in the project folder:
  `taskrail authorize --request ID`. A chat message can only take away: the agent can record your no, and TaskRail then refuses that item; it cannot record a yes.
  TaskRail relies on the client to show its prompt to you; a client or hook that answers by itself answers for you.
- **What a no does.** Worker and checks: TaskRail does not start them, in any task of this project, until you allow them yourself; an earlier permission for them
  ends. Without a refused check a result is never called verified; the other checks still run.
- **Items marked CANNOT BE BLOCKED** (reading, changing files, an outside service) A no is told to the worker agent in every later task too, not to a worker that is a fixed
  command. To be sure, refuse the worker too.
- **Each answer stands alone.** It has its own limits and end, and never raises those of another permission.
- **A limit in dollars.** "Keep it under $4": the agent passes `max_usd: 4` in `taskrail_new`, and the list shows it. An OpenClaw agent reports its cost when its turn
  ends, so a running one may go over; after that TaskRail refuses the next start. Its model is often known only then: the first start is allowed, and a model without a
  price makes the cost unknown and ends the starts. No MCP tool raises the limit. A yes "for 30 days" holds only for tasks with a dollar limit of at most this amount.
  A permission given without a dollar limit does not make an agent set one. Details: [WORKER_USAGE.md](WORKER_USAGE.md).
- **Withdraw:** `taskrail authorize --revoke` (everything) or `--revoke --request ID` (one answer). A worker that already runs is not stopped.
- **`setup-openclaw --worker-model provider/model`:** the worker uses this model, your chat keeps its own. The check stays the same, so weak work is not accepted; it can cost a
  correction. OpenClaw must know the model and allow it for the agent.
- **`setup-openclaw --ask-before-worker`:** one yes, one start. Checks stay allowed.
- **Upgrade:** a permission recorded by an earlier TaskRail works unchanged. An earlier TaskRail refuses a record that holds answers.

You can also approve once, in your terminal: one worker (your own OpenClaw agent), the exact checks it may run, the project folder, a limit per task and an end date
(90 days). `setup-openclaw` records it; `taskrail authorize --show`, `--check "..."`, `--command "..."` and `--revoke` change it. For every request that comes
through MCP, TaskRail compares what it is about to start with that record and refuses anything else: another worker or check, a larger limit, another project,
a changed program or script, a damaged or expired record. Adding a check with `authorize` keeps the end date; `--days` sets a new one.

Not covered: the approved agent has all the rights OpenClaw gives it, including other programs and the network; this is no sandbox (for one, see [OPENSHELL.md](OPENSHELL.md)). A program running as
your user can change the record or start TaskRail's command line itself. Files that an approved script loads, programs found through PATH, and OpenClaw's own
settings are not checked for changes. Commands you type yourself need no permission. The permission never approves or publishes work.

The time limit of a task also goes to OpenClaw (`--timeout`): the agent works in OpenClaw's gateway, where stopping the client alone would not end it.
When a run is over, TaskRail closes the worker's OpenClaw session (`openclaw sessions archive`; the transcript stays) before it checks anything. Otherwise a command the
agent left running would wake it later, and files could change after the check. A worker that ended its turn to wait for such a command counts as unfinished.
If OpenClaw does not confirm the closing, for example because its gateway is down, TaskRail runs no check and starts no new worker for that task until it does. If it never will, end the session yourself and say so in your terminal: `taskrail authorize --session-closed TASK`.
This holds for the worker approved with `setup-openclaw`, not for an `openclaw agent` command you typed yourself. Tokens used between the end of the turn and the closing, normally a few seconds, are not counted.
The token limit is counted after each run, so one run can go over it; the next run is then refused.

Is it really connected? `taskrail setup-openclaw --project <folder> --verify` changes nothing and ends with "Ready." or "NOT READY". TaskRail cannot notice
work an agent does without calling it: only an answer backed by `taskrail status` showing `verification: verified` was checked by TaskRail.
