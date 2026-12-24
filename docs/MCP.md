# Using TaskRail over MCP

`taskrail-mcp` is a stdio MCP server. It implements the lifecycle (`initialize` with version negotiation among 2025-06-18, 2025-03-26 and 2024-11-05, `ping`) and **tools only**.
Each tool runs the same CLI command you would type, in the server's working directory (the project).

| tool | CLI equivalent |
|---|---|
| `taskrail_init` | `taskrail init` |
| `taskrail_do` | a whole job in one call: `new`, permission, `run`, `proof --check-acceptance --strict`, and one correction ([details](#a-whole-job-in-one-call)) |
| `taskrail_new` | `taskrail new GOAL --check-command ...` |
| `taskrail_use`, `taskrail_tasks`, `taskrail_status` | `taskrail tasks use / list`, `taskrail status` |
| `taskrail_context` | `taskrail context --repo .` |
| `taskrail_permission` | none: asks a person, grants nothing ([how it works](OPENCLAW.md#permissions-what-taskrail-enforces)) |
| `taskrail_run` | `taskrail run --adapter ... --command ...` |
| `taskrail_proof`, `taskrail_review`, `taskrail_gate` | `taskrail proof / review / gate` |
| `taskrail_stats` | `taskrail stats` (read-only) |

`approve`, `reject` and `revise` are deliberately **not** exposed. Because `taskrail_run` can run any command, two further things stand behind that:

- Every command the server runs is marked `TASKRAIL_CONTEXT=mcp`, and whatever `taskrail_run` launches is marked as a worker and gets no signing key. `taskrail approve`, `taskrail reject`, `taskrail verify attest` and `taskrail contract freeze` refuse to run when the mark is present.
- With a signing key configured for the human (`TASKRAIL_SEAL_KEY_FILE`), `taskrail gate` accepts only approvals signed with it.

The first is a guard against accidents and well-behaved agents: a client that can run commands as your OS user can clear the mark. Only the second stops such a client, and only if it cannot read the key. See [trust boundary](TRUST_BOUNDARY.md).

`taskrail_new` takes `deliverable` (a list of files or directories). Verification and approval are bound to their contents; with none, the whole workspace is bound.

## A whole job in one call

`taskrail_do` starts the same commands as the single tools, one after another, without a model in between. It meets the same refusals and adds no right.
Give it `goal` (the whole requirement; the worker sees only this), `check_command`, `deliverable` and the limits the user named. TaskRail tells the worker the folder, the files
and the check. When the check fails, the approved worker agent starts again with the reason, once by default (`corrections`: 0 to 3; a number you name holds for the whole task), while the budget lasts and less than half of the
call's time is used. When something is not allowed yet, nothing starts and the call returns the numbered list; after the answer, call it with `task_id` alone. An approved worker
*command* gets no automatic correction, because TaskRail cannot tell it what was wrong.

## Limits the server applies

- **Time limit per call.** A tool call that runs longer than `TASKRAIL_MCP_TOOL_TIMEOUT` seconds (default 900) is stopped together with everything it started, and the client gets an error that names the variable. The server handles one call at a time, so a long call delays the next one until it ends or is stopped.
- **`taskrail_context` stays inside the server's working directory.** A `repo` that resolves outside it (a parent folder, another drive, a link that leads out) is refused.
- **Checks written through MCP are marked.** When a task's acceptance checks were written from inside a launched context, `verify` and `approve` print that fact; it is a note for the person approving, not a block.

## Clients
```bash
claude mcp add taskrail -- taskrail-mcp                   # Claude Code (user scope: add -s user)
codex mcp add taskrail -- taskrail-mcp                    # Codex CLI
```
Then allow a worker and a check once per project with `taskrail authorize` ([why](#permission-to-start-commands-change-after-020)); until then TaskRail starts nothing for the agent.

Codex's non-interactive `codex exec` refuses MCP calls that need approval; for a read-only tool such as `taskrail_status` you can set
`-c 'mcp_servers.taskrail.default_tools_approval_mode="approve"'` for that run. Any other client: launch `taskrail-mcp` over stdio with the project as the working directory.

**Claude Code for one project, without changing your own settings** (tested on 2.1.357 on Windows and 2.1.353 on Linux). Keep the server in a file, `mcp.json`:
```json
{"mcpServers": {"taskrail": {"command": "/path/to/venv/bin/taskrail-mcp", "args": []}}}
```
Copy `skills/taskrail` to `.claude/skills/taskrail` in the project if you want `/taskrail`, then allow a worker and a check and start Claude Code
(Linux and macOS shell; on Windows use the full paths of `Scripts/taskrail-mcp.exe`, `Scripts/taskrail-usage-wrap.exe` and `Scripts/python.exe` with forward slashes, and Git Bash for this quoting):
```bash
taskrail authorize --check "python3 check.py" --command 'taskrail-usage-wrap --format claude -- claude -p --model haiku --output-format stream-json --verbose --strict-mcp-config --tools Read,Write,Edit --permission-mode acceptEdits "Read BRIEF.md in this folder and do exactly what it says."'
claude --mcp-config mcp.json --strict-mcp-config --allowedTools "mcp__taskrail,Read,Write,Edit"
```
Because of `--allowedTools`, Claude Code itself does not ask before TaskRail tools run; what they may start is what you allowed with `authorize`.
`authorize` allows 250,000 tokens and 45 minutes for a task; set other limits with `--max-tokens` and `--max-minutes`.
An approved command is fixed text, so the agent writes the task into `BRIEF.md` first, and again after a failed proof. `authorize --worker` is for OpenClaw agents only.
Name TaskRail in the request ("have this done through TaskRail") or type `/taskrail`. Without that, Claude Code usually does a small job itself, without TaskRail.

**Codex CLI, with its sandbox on** (tested with `codex exec` 0.179.0 on Windows). In Codex's `config.toml`:
```toml
sandbox_mode = "workspace-write"      # the agent must be able to write BRIEF.md; read-only stops the correction
[windows]
sandbox = "unelevated"                # Windows only; without this section the tested run was read-only
[mcp_servers.taskrail]
command = "/path/to/venv/bin/taskrail-mcp"
default_tools_approval_mode = "approve"   # codex exec cannot ask; what TaskRail may start is still only what you authorized
```
- Copy `skills/taskrail` to `~/.codex/skills/taskrail`. Allow a worker with `taskrail authorize` as above, for example
  `taskrail-usage-wrap --format codex -- codex exec --json --sandbox workspace-write -c mcp_servers.taskrail.enabled=false "Read BRIEF.md in this folder and do exactly what it says. You are the worker: do not use TaskRail."`
  Without the `-c` option the worker has the TaskRail tools too; in a test it tried to start its own task again and used about four times the tokens.
- Codex starts `taskrail-mcp` outside its sandbox, so the worker and the check are not confined by it. TaskRail's `authorize` decides what starts.
- Codex passes only a few environment variables to the server. Name others the worker needs in `env_vars = ["NAME"]`.
- On Windows the first sandboxed command of a new Codex home took 2 to 3.5 minutes. In one of two runs the agent started the worker before `BRIEF.md` existed; the check
  rejected the result and a second correction passed. Let the agent confirm that the file exists before it starts the worker.

If `taskrail-mcp` is not on the client's PATH, give the full path of the venv script (for example `.venv/bin/taskrail-mcp`).

## Verify a server
`python scripts/mcp_conformance.py` speaks the protocol with a small stdlib client (initialize, negotiation, list, call, error cases, malformed input).
Results for Windows and two Linux hosts are in `docs/evidence/`.

## Permission to start commands (change after 0.2.0)
Through MCP, `taskrail_run` (live) and `taskrail_proof` start only what a person allowed for that project with `taskrail authorize`. Existing MCP users must
do this once per project, for example `taskrail authorize --command "python3 worker.py" --check "python3 -m pytest -q"`. The command line is unchanged.
Preflight covers the safety checks; a wait for free hardware (`TASKRAIL_ZEN=enforce`) is decided at the start itself. After such a wait the
permission is checked again: if it was withdrawn, expired or changed so that it no longer covers the run, nothing starts.
For the approved worker agent any change to the record counts. Withdrawing a permission does not stop a worker that already runs.
