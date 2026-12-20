# OpenClaw and ContextClaw (optional)

TaskRail never imports or requires OpenClaw. This page says what exists upstream, what TaskRail adds, and what has and has not been demonstrated.

## What OpenClaw already provides (checked 2026-12-20, secondhand docs plus local CLI help)

- An **MCP client registry**: `openclaw mcp set|list|show|unset` stores servers under `mcp.servers` in the OpenClaw config; configured MCP tools appear in the normal `coding` and `messaging` tool profiles and can be filtered per server (`toolFilter.include/exclude`) or denied (`tools.deny: ["bundle-mcp"]`).
- A **plugin SDK** (`register(api)` with hooks, routes, CLI commands and background services) and a plugin hub.
- Several community **budget / spend-cap plugins** (for example ClawGuard, AgentBill, ClawCap, Belay). TaskRail does not compete with them.
- **ContextClaw**: a context-management plugin whose v2 ledger records per-call estimates and provider **receipts** (actual tokens, cache tokens, cost kind, pricing snapshot).

Nothing found upstream offers independently executed acceptance checks, proof packets or approval gates, nor one resource report across runtimes. That is the gap TaskRail fills, so no upstream core change is proposed now.

## Three optional layers (smallest first)

1. **Tools: register `taskrail-mcp`** (no code, no plugin):
   `openclaw mcp set taskrail '{"command":"/path/to/venv/bin/taskrail-mcp"}'`
   Gives OpenClaw agents `taskrail_new`, `taskrail_run`, `taskrail_proof`, `taskrail_gate` and the rest (see [MCP.md](MCP.md)); `approve` is not exposed. Use `toolFilter` to limit the tools if wanted.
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
| OpenClaw agent calling TaskRail through MCP tools | **not demonstrated** (backend limitation above) |
| Second host | not demonstrated |
| ContextClaw receipt ingestion | unit-tested; dry run on a real ledger |
| Upstream contribution | not justified; see Recommendation |
