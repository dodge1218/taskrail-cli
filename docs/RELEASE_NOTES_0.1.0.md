# TaskRail 0.1.0 (alpha)

**What it is.** A small, dependency-free toolkit that puts a spec, a budget, code-run acceptance checks and a human approval gate around work done by any coding agent,
routes model calls to the cheapest lane with headroom, and reports spend honestly.

**What you can rely on (alpha, tested on Windows 11 and on two Linux hosts by clean install)**
- `taskrail` rails: `init, new, context, run, proof, gate, approve`; acceptance is decided by your command, not the worker's claim; killed runs are detected and recoverable.
- `taskrail-router`: API-key, subscription-CLI, free and remote (ssh) lanes with caps, reserve-then-settle ledgers and quarantine of damaged records.
- `taskrail-mcp`: tools-only MCP server, tested with an independent client and used from Claude Code and Codex CLI.
- `taskrail resources`: weekly resource accounting with `observed / calculated / reported / estimated / unavailable` labels.

**What is experimental (off by default)**: bounded context, guarded execution, interrupt supervision, economic lane ordering. The included experiments did **not** show these helping; see `docs/research/`.

**What is not included**: a sandbox, a credential manager, an OpenClaw integration, MCP resources or prompts, macOS validation beyond CI.

**Verified before release** (see `docs/COMPATIBILITY.md` for commands, OS versions and exact results): full unit suite on Windows and two Linux clean installs (273 tests),
independent MCP probe on all three, portability probe (concurrent writers, SIGKILL mid-append, timeouts with grandchildren, unusual paths), and real inference through a
prepaid Codex lane on both Linux hosts.

**Upgrade notes**: first public release; no migration.
