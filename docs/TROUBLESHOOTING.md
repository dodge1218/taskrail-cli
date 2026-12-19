# Troubleshooting

| symptom | cause and fix |
|---|---|
| `TaskRail is not initialized here. Run: taskrail init` | state lives in `.taskrail/` of the current directory; run `taskrail init` in your project (over MCP: `taskrail_init`) |
| `taskrail: command not found` | the venv is not active; activate it or call `.venv/bin/taskrail` (Windows: `.venv\Scripts\taskrail`) |
| `taskrail-router: error: --task must be a path to a task file` | `--task` takes a file; write the text to a file first |
| `Unknown adapter 'x'` on `taskrail run` | use `--adapter shell --command "..."`, or configure the adapter |
| task shows `interrupted` | the previous runner died (kill, reboot). Check the worker pid in the checkpoint, then `taskrail run` again |
| `task ... is already running` | a live runner owns the task; wait for it or stop it |
| paid calls blocked: ledger unreliable | a ledger has a torn or malformed record; see the `*.quarantine.jsonl` file, then `python -m taskrail.ledgerio accept LEDGER --note "..." --haircut-usd N` |
| `The 'MODEL' model is not supported when using Codex with a ChatGPT account` | the CLI's default model is not available to that login; add `-m <supported model>` to the lane's `cmd` |
| resource report says `Data quality: partial` | something is estimated or unavailable (see the lines under it); it is never silently exact |
| footer shows `Weekly allowance: unavailable` | the provider exposes no allowance telemetry for that lane; nothing is guessed |
| Windows: `bash` not found / WSL launcher message | install Git for Windows or set `TASKRAIL_BASH` to a real bash; the WSL launcher is not accepted |
| `cannot write under the TaskRail home` | `~/.taskrail` (or `$TASKRAIL_HOME`) is read-only or owned by another user; set `TASKRAIL_HOME` to a writable directory |
| MCP client cannot start the server | give the absolute path to `taskrail-mcp`; run `python scripts/mcp_conformance.py --server "<that path>"` to check it |
| a run hangs on timeout (older versions) | fixed: timed-out workers are killed with their whole process tree (`shell.run_tree`) |

Still stuck: run `python scripts/release_check.py` (checks the installed product) and open an issue with the output, your OS and Python version. Do not paste keys or ledgers.
