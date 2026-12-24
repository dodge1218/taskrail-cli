# Architecture

```text
                       +--------------------+
 you / any agent  -->  |  CLI  or  MCP      |   same implementation: the MCP server shells to the CLI
                       +---------+----------+
                                 v
   rails:  spec -> context pack -> budget -> worker command -> proof packet -> approval gate
                                 |
                                 v  (optional, for model calls)
   router: policy per tier -> lane with headroom -> run -> ledger (reserve, then settle)
             lanes: API key | subscription CLI | free key | remote CLI over ssh
                                 |
                                 v
   ledgers (JSONL, cross-process lock, damage quarantined) -> resource accounting -> report
```

## Layers and where runtime-specific code lives
| layer | modules | runtime-specific? |
|---|---|---|
| rails: specs, checks, proof, gates, recovery | `cli.py`, `shell.py` | no |
| ledgers | `ledgerio.py` | no |
| router and lanes | `router.py`, `routing.py`, `pools.py`, `onboard.py` | provider adapters selected by config; none is mandatory |
| MCP server | `mcp_server.py` | thin adapter over the CLI |
| resource accounting | `resources.py` | readers for Claude Code and Codex logs are adapters; the ledger and report are generic |
| Codex subscription provider | `codexpro.py` | adapter, loaded only when a lane asks for it |
| transcript audit | `audit.py` | reads Claude Code and Codex logs only |
| experimental | `bounded.py`, `guarded.py`, `interrupts.py` | off by default |

Three levels of "integration" are kept apart: **tool invocation** (an agent calls TaskRail), **runtime control** (TaskRail launches and limits a worker), and **full orchestration**.
Only the first is demonstrated across runtimes; see [COMPATIBILITY.md](COMPATIBILITY.md).

## State on disk
- Per project: `.taskrail/` (task specs, context manifests, events, proof packets, run artifacts). A run records its runner pid so an interrupted run is detected and the task can be re-run.
- Per user: `~/.taskrail/` or `$TASKRAIL_HOME` (router config, spend ledgers, resource ledger). Nothing else is written outside the project and that directory.

## Failure model
Ledgers are append-only. A torn or malformed record is preserved in a quarantine file and counted; paid calls are blocked until it is reviewed. Concurrent writers append under one lock.
A killed runner leaves the task `interrupted`, not `running`. A timed-out worker is stopped together with everything it started, including processes that left its process group (Windows: a Job Object; Linux: child-subreaper tracking; other POSIX systems: the process group only). Processes left running when a worker or check exits by itself are stopped too. A process started by something else at the worker's request (a system service, a container daemon) is not covered: this is lifecycle enforcement, not a sandbox.
