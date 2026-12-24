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
| ledger is shorter than before, or has changed in its earlier part | rows that TaskRail had seen are gone, also after you deleted or rotated the file yourself. Restore it, or look at the provider's usage page and run the same `accept` with the missing dollars; then start the router again |
| `The 'MODEL' model is not supported when using Codex with a ChatGPT account` | the CLI's default model is not available to that login; add `-m <supported model>` to the lane's `cmd` |
| resource report says `Data quality: partial` | something is estimated or unavailable (see the lines under it); it is never silently exact |
| footer shows `Weekly allowance: unavailable` | the provider exposes no allowance telemetry for that lane; nothing is guessed |
| Windows: `bash` not found / WSL launcher message | install Git for Windows or set `TASKRAIL_BASH` to a real bash; the WSL launcher is not accepted |
| `cannot write under the TaskRail home` | `~/.taskrail` (or `$TASKRAIL_HOME`) is read-only or owned by another user; set `TASKRAIL_HOME` to a writable directory |
| MCP client cannot start the server | give the absolute path to `taskrail-mcp`; run `python scripts/mcp_conformance.py --server "<that path>"` to check it |
| a run hangs on timeout (older versions) | fixed: timed-out workers are stopped with everything they started (`shell.run_tree`, `taskrail/proctree.py`) |
| a server my worker started is gone after the run | by design: nothing a worker or check started outlives it. Set `TASKRAIL_KEEP_BACKGROUND=1` in your own shell to allow background processes |
| `Refused: ... is a human or verifier decision` | `approve`, `verify attest` and `contract freeze` do not run inside a worker, a check, a tool command or the MCP server. Run them from your own shell |
| gate says the approval is from an older TaskRail | approvals are now separate signed records; review and run `taskrail approve` again ([migration](MIGRATION_0.2.1.md)) |
| `verified` became `inconclusive (stale)` after I edited an unrelated file | with no `--deliverable`, the whole workspace is bound. Declare the task's outputs with `--deliverable` to bind only those |
| my tool command lost an environment variable | commands chosen by a model get no secret-named variables. Exempt one by name: `TASKRAIL_ENV_KEEP=NAME` |

Still stuck: run `python scripts/release_check.py` (checks the installed product) and open an issue with the output, your OS and Python version. Do not paste keys or ledgers.
