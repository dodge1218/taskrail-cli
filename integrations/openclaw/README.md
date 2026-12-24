# TaskRail for OpenClaw

**Give your AI agents a budget, not just a task.** TaskRail plugs into OpenClaw as a standard MCP server. Your agent
gets tools to:

- create bounded tasks with a token and time budget;
- run workers under those limits;
- have an independent acceptance check decide whether the work is done;
- read back state and proof.

TaskRail itself is provider-independent: the same server works with Claude Code, Codex and any other MCP client. No
OpenClaw plugin is needed, because OpenClaw's own MCP client is enough.

| | Status |
|---|---|
| OpenClaw **2026.12.16** | **Tested**: `openclaw mcp add` with live probe, `mcp doctor` ok, agent calling the tools end to end (evidence below). |
| OpenClaw 2026.4.9 | Registration accepted; its `codex-cli` backend did not forward MCP tools to the agent (see `docs/OPENCLAW.md`). Not supported. |
| Other versions | Untested. Any version whose MCP client supports stdio servers under `mcp.servers` should work. |
| TaskRail | This repository. `taskrail --version` prints 0.2.1. The older 0.2.0 does not have everything on this page. |
| Python | 3.10+; standard library only. |

## 1. Install and set up (one command)

```bash
git clone https://github.com/dodge1218/taskrail-cli taskrail && cd taskrail
python3 -m venv .venv && .venv/bin/pip install .
.venv/bin/taskrail setup-openclaw --project /path/to/your-project
```

(Windows: `.venv\Scripts\pip` and `.venv\Scripts\taskrail`.) `--project` is the folder TaskRail may work in; its state
lives in `<project>/.taskrail`. The command shows a plan and asks `y/N` first (`--yes` skips it; with no terminal and no
`--yes` it changes nothing and exits 2). It tests the server, runs `openclaw mcp add taskrail ...` (an MCP server is a small
program OpenClaw starts to give its agent extra tools), installs the skill, and prints the snippet a sandboxed agent needs.
It also records your permission for this project: your own OpenClaw agent as the worker, and the checks you name with
`--check "..."` (up to 250,000 tokens and 45 minutes per task, for 90 days). `--ask-before-worker` asks before every start instead.
Beyond that it approves no tool calls, changes no provider logins, edits no sandbox settings, and does not overwrite a different
`taskrail` server or skill that already exists. Options: `--agent ID`, `--workspace DIR`, `--openclaw "openclaw --profile X"`,
`--worker-model provider/model`, and `--verify` (changes nothing; ends with "Ready." or "NOT ready").

If OpenClaw's gateway is running, stop it before the first setup. OpenClaw 2026.12.16 tests a new tool server before it saves it, and
does that only while its gateway is stopped. Otherwise `openclaw mcp add` fails with "requires exclusive offline state ownership", and
the setup stops before it records a permission. Stop the gateway, run the command again, then start the gateway.

If `taskrail setup-openclaw` is an unknown command, your copy is too old for this page: the published 0.2.0 has neither this command nor
`taskrail authorize`, which the manual steps below use. The command was run against real OpenClaw 2026.12.16 on Windows and Linux
(23 December 2026).

## 2. Manual alternative: register by hand

```bash
.venv/bin/python integrations/openclaw/smoke_test.py "$PWD/.venv/bin/taskrail-mcp"   # prints SMOKE OK; no model, network or OpenClaw needed
# stop the OpenClaw gateway first: `mcp add` tests the server, and OpenClaw allows that only while the gateway is stopped
openclaw mcp add taskrail \
  --command "$PWD/.venv/bin/taskrail-mcp" \
  --cwd /path/to/your-project          # TaskRail keeps its state in <project>/.taskrail
openclaw mcp configure taskrail --timeout 960   # a worker runs inside one call; OpenClaw's own limit is shorter
openclaw mcp doctor taskrail --probe            # also needs the gateway stopped; or skip it
cd /path/to/your-project                        # allow what the agent may start; without this TaskRail starts nothing for it
/path/to/taskrail/.venv/bin/taskrail authorize --worker "openclaw agent --agent main --json" --check "python3 -m pytest -q"
```

If you cannot stop the gateway, `openclaw mcp add ... --no-probe` saves the server without testing it.

The smoke test creates a task with a budget and an acceptance check, runs a worker, and requires TaskRail's own verdict
to be `verified`.

`mcp add` connects and lists the tools before saving. The equivalent config is in
[`config/mcp-taskrail.json5`](config/mcp-taskrail.json5).

The tools reach the agent as `taskrail__<tool>` in the normal `coding` and `messaging` tool profiles.

- **If your agent runs sandboxed** (for example OpenShell), the sandbox tool policy is a second gate. Also add the
  tools there; see [`config/agent-sandboxed.json5`](config/agent-sandboxed.json5).
- **Approvals:** these tools carry no safety annotations, so prompting session postures ask before each call.
  `openclaw mcp configure taskrail --approval approve` stops that if you want unattended use.

## 3. Manual alternative: teach the agent (the setup command does this)

Copy the skill into your workspace:

```bash
mkdir -p ~/.openclaw/workspace/skills && cp -r integrations/openclaw/skills/taskrail ~/.openclaw/workspace/skills/
openclaw skills list | grep taskrail      # should say: ✓ ready
```

If it says `excluded`, the agent has a skills allowlist (`agents.entries.<id>.skills`); add `"taskrail"` to it.

[`skills/taskrail/SKILL.md`](skills/taskrail/SKILL.md) tells the agent:

- to do the whole job with one call, `taskrail_do`;
- that each `check_command` item is one complete command line;
- to show TaskRail's numbered permission list unchanged and wait for the answer;
- to report TaskRail's verdict rather than its own;
- that it cannot approve its own work.

(The installed copy is `taskrail/data/openclaw_skill/SKILL.md`; a test keeps the two identical.)

## 4. Use it

Talk to your agent normally and include the budget:

> Use TaskRail for this: add input validation to `parse_order`. Budget 50,000 tokens and 10 minutes. Acceptance:
> `python3 -m pytest -q tests/test_orders.py`. Tell me the verdict and what it used.

The worker is the one you allowed at setup. A check you have not allowed yet appears in a numbered list, and nothing starts before you answer.

## Tools (from `tools/list`)

| Tool | Arguments | What it does |
|---|---|---|
| `taskrail_init` | none | Creates `.taskrail/` in the project (idempotent). |
| `taskrail_do` | `goal`, `check_command[]`, `deliverable[]`, `max_tokens`, `max_usd`, `max_minutes`, `isolation`, `corrections`, `ask_first`, `uses[]`, `estimate`, `command`; later `task_id`, `instructions` | A whole job in one call: task, permission, worker, check, and one correction by default ([details](../../docs/MCP.md#a-whole-job-in-one-call)). |
| `taskrail_new` | `goal` (required), `check_command[]` (each one full command line), `deliverable[]`, `max_tokens`, `max_usd`, `max_minutes`, `isolation`, `agent_command`, `allow[]` | Creates a bounded task spec and makes it active. |
| `taskrail_context` | `repo` (default `.`), `task_id` | Writes the context manifest. A run makes it itself when it is missing. |
| `taskrail_run` | `dry` (default **true**), `adapter` (e.g. `shell`), `instructions` (for the approved agent) or `command` (an approved command), `task_id` | Dry: checkpoint only. `dry: false`: executes the worker under the task's limits. |
| `taskrail_permission` | `uses[]`, `estimate`, `command`, `days`; later `request`, `refuse[]` | Makes one numbered permission list for the user, reads the answer, or records a no from the chat. It cannot record a yes. |
| `taskrail_proof` | `check_acceptance` (default true), `task_id` | TaskRail runs the acceptance checks itself and writes a proof packet with a verdict. |
| `taskrail_status`, `taskrail_tasks`, `taskrail_use`, `taskrail_review`, `taskrail_stats` | `taskrail_use`: `task_id` | State, task list, select task, compact review, local resource use. |
| `taskrail_gate` | `action`: merge, publish or submit | Whether that gate would pass. |

`approve`, `reject` and `revise` are deliberately **not** exposed: approval stays a human step in a terminal.

## Budgets: what is hard and what is not

| Limit | Kind | Behaviour |
|---|---|---|
| `max_minutes` | **hard** | The worker process is stopped when the run reaches it. |
| `max_tokens` | **hard at admission** | A run is refused before it starts once the task's recorded usage has reached the budget. |
| Tokens inside a running worker | **soft** | TaskRail does not intercept a model call that is already in flight. The run's usage counts against the budget only if the worker reports it: start it through `taskrail-usage-wrap` (below). A run without a report is recorded as unreported and does **not** use up the budget. |

Example budgets: a small fix `max_tokens: 50000, max_minutes: 10`; a refactor `max_tokens: 250000, max_minutes: 45`
(the CLI default).

### What you can decide up front

| Question | Today |
|---|---|
| How much may it spend? | Say it in your message ("budget 200,000 tokens and 5 minutes"). It applies to the workers of that task, not to your chat with the agent. |
| What may it start? | Only the worker and checks you approved at setup (`taskrail authorize --show`). TaskRail refuses others. The approved agent itself is not sandboxed. |
| Can it run while I am away? | Yes, with the worker approved at setup, a budget and a check in the message. With `--ask-before-worker` it waits for your answer. |
| Can I approve one part and decline another? | Yes, per task (`taskrail approve`, `reject`, `revise`), after the proof. Not per file or per permission. |
| May it publish? | No. That needs named files and an approval signed with your key; see [TRUST_BOUNDARY](../../docs/TRUST_BOUNDARY.md). |
| What does "verified" mean? | The check named in the task passed when TaskRail ran it. Nothing else was verified. A finding that only the agent reports is not verified. |

If you type `/taskrail` before the setup, OpenClaw does not know the word: the agent may do the work **without** TaskRail and without telling you.
After the setup, the answer names TaskRail's verdict and the worker tokens. If it does not, TaskRail was not used.

### Make a worker's tokens count

Put `taskrail-usage-wrap` in front of the worker command. An OpenClaw agent, Codex or Claude Code can be the worker:

```bash
taskrail-usage-wrap --format openclaw -- openclaw agent --agent <worker-id> --json -m "<instructions>"
taskrail-usage-wrap --format codex    -- codex exec --json "<instructions>"
taskrail-usage-wrap --format claude   -- claude -p --output-format stream-json --verbose "<instructions>"
```

The worker's cost is then recorded in the task. The conversation of the agent that calls TaskRail is **not** part of the
task budget.

## Worker isolation and OpenShell

`taskrail_run` executes the worker where `taskrail-mcp` runs, in its working directory, and the task's `allow` paths are a note to the
worker and the reader: they are recorded, **not enforced**. For a worker that can work only inside an OpenShell sandbox, set it up once with
`taskrail isolate` and ask for it per task with `isolation: "openshell"`: [docs/OPENSHELL.md](../../docs/OPENSHELL.md). Keep the agent itself
sandboxed as well (step 2). A comparison with recorded runs: [`examples/openshell_assessment/`](../../examples/openshell_assessment/).

## Minimal working demonstration (MEASURED, 2026-12-21)

[`evidence/openclaw-taskrail-mcp-demo.json`](evidence/openclaw-taskrail-mcp-demo.json): OpenClaw 2026.12.16, an agent
whose only work tools were `taskrail__*`, and the same one-line instruction three times.

| Attempt | Outcome | Cause | Fix |
|---|---|---|---|
| 1 | failed | The agent split the check command into words | The schema now says each item is one complete command line |
| 2 | failed | The agent omitted `dry: false`, so nothing executed | The schema now states the dry default |
| 3 | **verified** | `taskrail_proof` ran the acceptance check itself: `pass` | (31,840 tokens for the turn) |
| 4 | **verified** | shorter prompt (no tool details), skill installed but excluded by the agent's allowlist | 31,647 tokens |
| 5 | **verified** | same short prompt, **skill loaded** (`skills list`: ready; present in the system prompt report) | 36,946 tokens |

In both failed attempts the agent reported "failed" rather than claiming success, because the verdict came from
TaskRail's check, not from the agent. These are single runs with one model (`openai/gpt-6-luna` through an existing
Codex subscription); they show the path works, not how reliably every model follows it.

These runs are older than the permission step: today the worker command and the check in this prompt must first be allowed with
`taskrail authorize`.

The short prompt used in attempts 4 and 5:

> Use TaskRail: write hi into hello.txt. Budget 2,000 tokens and 1 minute. Acceptance: grep -qx hi hello.txt.
> Worker command: echo hi > hello.txt. Tell me the verdict and the limits.

## Expected responses

Each tool returns text content with the CLI's own output, and `isError: true` when the command fails. Examples, from
the run above:

```text
taskrail_new    -> Wrote <project>/.taskrail/tasks/task-<id>.json / Active task: task-<id>
taskrail_run    -> Worker finished (exit 0). Not checked yet. Next: taskrail proof --check-acceptance / Run run-<id>. Artifacts: <project>/.taskrail/task-artifacts/...
taskrail_proof  -> Wrote <project>/.taskrail/task-artifacts/task-<id>/proof.json / Verification: verified
taskrail_status -> project / task / state: proof_ready / approval: pending / proof exists: true / events: 7
```

The receipt is `proof.json`: the acceptance checks TaskRail ran (command, exit code, stdout/stderr paths), the
verdict with reasons, and digests binding it to the files. [`evidence/proof-attempt3.json`](evidence/proof-attempt3.json)
is a real one.

## Models and providers

TaskRail does not call a model in this path. The OpenClaw agent uses whatever model and provider login OpenClaw is
configured with; worker commands you give `taskrail_run` use their own. TaskRail never reads OpenClaw's credentials.

## Security boundaries

- Approval is not exposed over MCP; an agent cannot approve its own work.
- `taskrail_run` executes a command on the machine where `taskrail-mcp` runs. Treat it like a shell tool. Keep
  approvals on (`--approval prompt`) unless the agent runs sandboxed.
- TaskRail is not a sandbox. Isolation comes from OpenShell or the host; TaskRail records and verifies.
- A worker that can write to the verifier, its check or the receipts could forge them. Keep checks outside the
  worker's writable paths ([docs/TRUST_BOUNDARY.md](../../docs/TRUST_BOUNDARY.md)).
- Shown with evidence: the same project program sent data away and wrote outside the project without OpenShell, and could do neither with
  it: [recorded runs](../../examples/openshell_assessment/). One synthetic project, not a security audit.

## Reference: budgeted parallel workers with live resource state

[`examples/lanes/`](../../examples/lanes/) is the orchestrator built for the OpenClaw Challenge. Its MCP server
(`examples/lanes/harness/mcp_server.py`; tools `taskrail_plan`, `taskrail_start`, `taskrail_status`,
`taskrail_result`, `taskrail_stop`) gives an OpenClaw agent:

- per-session token reservations, atomically admitted against a run budget, with queueing when the run is full;
- execution timers;
- live spend and remaining budget while workers run;
- controller-run verification and targeted retries.

The end-to-end run is in [`examples/lanes/demo/README.md`](../../examples/lanes/demo/README.md).

It is a **reference implementation, not yet a general tool**:

- It runs the bundled security-lane workload.
- It reads usage from OpenClaw's Codex-harness transcripts.
- It expects the isolated OpenClaw + OpenShell layout in
  [`examples/openshell_assessment/SETUP.md`](../../examples/openshell_assessment/SETUP.md).

Configuration: [`config/mcp-taskrail-lanes.json5`](config/mcp-taskrail-lanes.json5). Concurrency is `LN_CONCURRENCY`
(default 3); how many sessions actually run at once is set by admission (budget, orchestrator allowance, and
`LN_WORKER_CAP` + `LN_HEADROOM` per session). Admission there is hard; spend
inside a running session is soft (stopped at its cap, with reserved headroom). Known limits and next steps are in
[`examples/lanes/POST_COMPETITION.md`](../../examples/lanes/POST_COMPETITION.md).

## Troubleshooting

| Symptom | Fix |
|---|---|
| Agent says no TaskRail tools are available | `openclaw mcp list`; start a new session; if the agent is sandboxed, add `tools.sandbox.tools.alsoAllow: ["taskrail__*"]`; check the agent's tool profile is not `minimal`. |
| `mcp add`, `mcp doctor --probe` or the setup says it "requires exclusive offline state ownership" | Stop the gateway, run the command again, start the gateway. Or save without a test: `openclaw mcp add ... --no-probe`. |
| "Not authorized" | The worker, check or limit is not one you allowed. In your terminal, in the project folder: `taskrail authorize --show`, then `--worker`, `--command`, `--check` or `--request ID`. |
| Every call asks for approval | Expected in prompting postures; `openclaw mcp configure taskrail --approval approve` if you want unattended use. |
| Proof fails with "No such file" or a usage error | The check command was split into words; pass one complete command line per item. |
| Run "checkpointed", nothing happened | The run was dry; pass `dry: false` with `adapter` and `command`. |
| Run refused: token budget exhausted | Expected: the task used its budget. Raise `max_tokens` in a new task or review the work. |
| Long tool calls time out | `setup-openclaw` gives the server 16 minutes per call. If you registered it by hand: `openclaw mcp configure taskrail --timeout 960`. For longer work use the lanes orchestrator's start/status pattern. |
| `taskrail-mcp: command not found` | Use the absolute path of the venv script in `--command`. |

## Fresh-install test (MEASURED, 2026-12-21)

The manual steps of that day (sections 2 and 3, without `authorize` and `--timeout`, which came later) were run on Linux, with a brand-new `HOME` and OpenClaw state
directory, OpenClaw 2026.12.16 already installed, and no prior TaskRail, config or credentials:

| Step | Time |
|---|---|
| `git clone` | 0.3 s |
| `python3 -m venv .venv` | 3.0 s |
| `pip install .` | 2.9 s |
| `smoke_test.py` (initialize, tools/list, init, new, context, run, proof, status) | 0.5 s, `SMOKE OK`, `Verification: verified` |
| `openclaw mcp add` (connects and lists the tools before saving) | 3.8 s |
| `openclaw mcp doctor taskrail --probe` | 3.2 s, `taskrail: ok` |
| copy skill + `openclaw skills list` | 3.7 s, `✓ ready taskrail` |
| **total** | **17 s of commands** |

Not covered by that test: installing OpenClaw itself and logging in to a model provider (both are OpenClaw's own
setup), and an agent turn. The clone came from a local copy of the publication candidate, because the branch is not
public yet. Agent turns calling the tools are the separate recorded runs above, on an isolated OpenClaw profile. So
the five-minute target holds for a user who already runs OpenClaw. It is a local reproduction, not an independent
one.
