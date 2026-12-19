# Using TaskRail over MCP

`taskrail-mcp` is a stdio MCP server. It implements the lifecycle (`initialize` with version negotiation among 2025-06-18, 2025-03-26 and 2024-11-05, `ping`) and **tools only**.
Each tool runs the same CLI command you would type, in the server's working directory (the project).

| tool | CLI equivalent |
|---|---|
| `taskrail_init` | `taskrail init` |
| `taskrail_new` | `taskrail new GOAL --check-command ...` |
| `taskrail_use`, `taskrail_tasks`, `taskrail_status` | `taskrail tasks use / list`, `taskrail status` |
| `taskrail_context` | `taskrail context --repo .` |
| `taskrail_run` | `taskrail run --adapter ... --command ...` |
| `taskrail_proof`, `taskrail_review`, `taskrail_gate` | `taskrail proof / review / gate` |

`approve`, `reject` and `revise` are deliberately **not** exposed: an agent cannot approve its own work.

## Clients
```bash
claude mcp add taskrail -- taskrail-mcp                   # Claude Code (user scope: add -s user)
codex mcp add taskrail -- taskrail-mcp                    # Codex CLI
```
Codex's non-interactive `codex exec` refuses MCP calls that need approval; for a read-only tool such as `taskrail_status` you can set
`-c 'mcp_servers.taskrail.default_tools_approval_mode="approve"'` for that run. Any other client: launch `taskrail-mcp` over stdio with the project as the working directory.

If `taskrail-mcp` is not on the client's PATH, give the full path of the venv script (for example `.venv/bin/taskrail-mcp`).

## Verify a server
`python scripts/mcp_conformance.py` speaks the protocol with a small stdlib client (initialize, negotiation, list, call, error cases, malformed input).
Results for Windows and two Linux hosts are in `docs/evidence/`.
