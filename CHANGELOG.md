# Changelog

## Unreleased

- Fix: `pid_alive` on Windows declared no ctypes prototypes, so a 64-bit process HANDLE could be truncated; the one unexplained access violation seen on windows-latest/3.10 is most likely this. Prototypes are now explicit and a test covers it.
- Proof Lab statistics: paired intervals (Newcombe paired Wilson for success, paired bootstrap for tokens and cost), `--block` pairing, declared non-inferiority margin; overlapping unpaired intervals are never read as equivalence.
- OpenClaw: read-only ContextClaw receipt ingestion (`taskrail resources ingest --contextclaw`), a documented MCP registration, an independent completion-receipt example and one end-to-end demonstration (see docs/OPENCLAW.md for what is and is not demonstrated).
- GitHub issue form for benchmark results.

- Proof Lab (alpha): versioned benchmark schema, `taskrail-bench` (record, export, validate, summarize, tables), 5 normalized experiment submissions (798 primary executions plus one follow-up), generated results tables, one-prompt contribution flow, PR template, CI job, zero-cost demo, domain profiles (security, science, model vetting).

## 0.1.0 (release candidate)

First public release. Alpha: the interfaces may change.

Added since the internal builds
- **Resource accounting** (`taskrail resources`, `docs/RESOURCES.md`): a unified, idempotent, concurrency-safe ledger of subscription, metered, promo, free and local usage with
  provenance labels, weekly windows, credit tracking, duplicate reconciliation and an auditable explanation of every total. Opt-in economic lane ordering that never falls through to metered billing.
- **Codex subscription provider** (`taskrail codex`): login and plan verification through the official CLI, real token booking for Codex lanes, a validation gate.
- **Interrupted-run recovery**: a run that is killed no longer leaves the task `running`; it is detected, recorded and re-runnable; concurrent runs of one task are refused.
- **MCP**: `taskrail_init`, protocol-version negotiation (2025-06-18, 2025-03-26, 2024-11-05), `--flag=value` argument passing, and an independent conformance probe.
- **Portability fixes** found by clean installs on Windows and two Linux hosts: whole-process-tree kill on timeout (`shell.run_tree`), run footer counted the run's own first-second spend,
  zero-config footer reads the router ledger, subscription lanes are no longer labelled free, clean errors for unwritable homes and non-file `--task`.
- Experiments 2 to 4 with their data, including negative results (`docs/research/`). Experimental mechanisms (bounded context, guarded execution, interrupts) stay off by default.
- Docs reorganised: README, architecture, MCP, providers, troubleshooting, compatibility with recorded evidence; research material moved to `docs/research/`.

Known limitations: not a sandbox; MCP offers tools only; Claude Code exposes no allowance telemetry locally; macOS is CI-tested only; OpenClaw integration is not started.

## Earlier internal builds (included in 0.1.0)

- `taskrail-audit`: decision-reuse headroom metric (ceiling, Claude only); docs/research/HARNESSMM_INTEGRATION.md compares HarnessMM with TaskRail.

- `taskrail-audit`: local, read-only, streaming audit of Claude Code and Codex transcripts (dedup, cache write/read/rebuild analysis with the TTL read from the usage records, fixed-prefix and growth, repeated tool calls, subagent cost by model, latency). Writes sanitized Markdown and JSON; no network, no credentials, no model calls. Docs: `docs/research/AUDIT_METHOD.md`, `docs/research/AUDIT_REPORT.md`, `docs/research/case-study/`; example output in `examples/audit/`.

- Router: Anthropic API adapter; policy routing across accounts (free key, subscription CLIs, API keys) with a
  decision log; subscription-CLI workers with a scrubbed environment and a paid-wrapper guard; a deliberately paid
  CLI lane with its own budget; provider usage-meter floors; accounts can be `disabled`.
- Account pools with least-recently-used rotation and cooldown backoff on rate or quota limits; lanes that run on
  another host over ssh (own login per machine, task in a private temp dir, secrets scrubbed remotely).
- `taskrail-onboard`: one screen with every lane's account, limits and next step; guided private-window login.
- Ledgers: one cross-process locking protocol (`ledgerio`); torn or malformed records are preserved and flagged,
  paid calls are blocked while a ledger is unreliable, `accept` records a reviewed haircut in an audit file.
  Evaluation and prototype of SQLite accounting (`docs/research/LEDGER_SQLITE.md`, not wired in).
- Tests no longer assume any machine-specific path; CI runs on Linux, Windows and macOS.
- `scripts/release_check.py`: builds sdist and wheel, installs into fresh virtualenvs, verifies zero dependencies, entry points, a smoke flow, credential isolation and budget enforcement on the installed product.
- `bench/`: reproducible harness comparing a native agent run with the same agent inside a rail (tokens, cache-read tokens, cost, latency, success), with task fixtures proven unsolved-as-shipped and solvable. Ships no results.
- The example router config is now packaged (`taskrail/data/router.example.json`) so an installed copy can onboard; README rewritten.

## 0.1.0

First public version.

- `taskrail` CLI: task specs, context manifests, budgets (tokens, minutes, no-progress), controlled
  worker runs, proof packets with executable acceptance checks, review, approve/reject/revise, and
  merge/publish/submit gates. Queue planning and policy-gated dispatch with receipts and exports.
- Token budgets are enforced: `taskrail run` passes the remaining budget (`TASKRAIL_MAX_TOKENS`)
  and a usage file (`TASKRAIL_USAGE_FILE`) to the worker and refuses further runs once spent.
- `taskrail-mcp`: stdio MCP server. Approve, reject and revise are not exposed.
- `taskrail-router`: tool-using OpenAI worker with a path-confined file toolset, a command
  denylist, per-account limits and a reserve-then-settle spend ledger. Configured in
  `~/.taskrail/router.json`.
- `taskrail-usage-wrap`: token reporting and caps for Codex and Claude Code CLI workers.
- `evals/log_meter/`: measure prompt-cache re-reads and context growth in Claude Code and Codex logs.
