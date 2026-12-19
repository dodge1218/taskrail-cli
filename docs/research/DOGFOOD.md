# Dogfood: TaskRail builds TaskRail

Three rails ran in parallel, one per git worktree, each with its own `.taskrail/` state.

| Rail | Worker turns | Acceptance check (run by TaskRail, not the worker) | Result |
|---|---|---|---|
| MCP server (`taskrail/mcp_server.py`) | 32 | `tests.test_mcp_server`, `tests.test_cli` | MCP test pass; `test_cli` "failed" by timeout (bug 3) |
| CLI usage wrapper (`taskrail/usage_wrap.py`) | 24 | `tests.test_usage_wrap` | pass; run mis-labelled `idle` (bug 2) |
| Ledger reservations (`taskrail/router.py`) | 17 | `tests.test_router_ledger` | pass |

- Worker: the router (`taskrail-router`), OpenAI gpt-5.4, effort medium; budget 4M tokens / 45 min per rail.
- Spend (from the ledger): 55 calls, 1.15M input tokens (89% cached), 44k output, **$1.24**, 7 minutes wall clock for all three.
- Every rail's diff was reviewed by a second model (Claude) before merge. Review changes:
  - MCP: `--` before positionals (a goal starting with `-` was parsed as a flag); UTF-8 on stdio and subprocess.
  - Usage wrapper: the "overshoot at most one turn" claim was wrong for `codex exec` (usage only at run end) and for Claude unless per-call `assistant` usage is read; added that, plus `.cmd` shim resolution on Windows.
  - Ledger: timeouts no longer settle reservations to zero (the call may have been billed); only HTTP error statuses do. Other scripts that read the same ledger were updated so reservations are not double-counted.

## Bugs TaskRail found in itself

1. **Ledger label and prompt-cache key collided across rails.** Both were derived from the task file name (`BRIEF.md`), so parallel rails were indistinguishable in the ledger and shared a cache key. Now prefixed with the work tree name.
2. **`taskrail run` decoded worker output with the Windows code page.** A UTF-8 byte (0x9d) crashed the reader thread, stdout was lost, and a productive run was classified `idle`. All subprocess calls now decode UTF-8 with replacement. Regression test added.
3. **Acceptance checks had a hard 60 s timeout.** A real test suite (about 2 min) "failed" the gate with return code `None`. Default is now 900 s, overridable per check with `timeout_seconds`.
4. **Router could not work on a repo other than the one holding its budget files.** Its config now lives in `~/.taskrail/router.json`.

Suite after merge: 54/54 on Windows.
