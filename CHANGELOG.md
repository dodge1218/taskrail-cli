# Changelog

## Unreleased

Fixed
- Pinned interrupt detectors now stay pinned when outcomes are logged under `source:kind` labels (as the bounded supervisor writes them); before, `Thresholds.adapt` could move `template_nonconformance` and `command_failing`.

## 0.2.0 (alpha)

Pre-1.0 minor release: new commands and files, and **intentional behavior changes** listed below. See [docs/MIGRATION_0.2.md](docs/MIGRATION_0.2.md).

Behavior changes (intentional, documented)
- **Default dependency gate is now `verified`** (was `proof_ready`). A proof packet existing no longer lets a dependent task start; the dependency must have a fresh `verified` result. Restore the old behavior with `taskrail policy set --dependency-gate proof_ready` (still available, no longer the default).
- **`taskrail approve` refuses `failed` verification, and refuses `inconclusive` or stale verification unless `--accept-unverified --note "why"`** is given (recorded as a human decision). A task with no mandatory acceptance check can no longer be strict-green.
- **`proof --strict` now also requires `verified`** (a pending manual mandatory check is inconclusive; use `--optional-check` for advisory checks).
- **Approvals are bound to the verified state** (contract, deliverable digests, policy); `taskrail gate` blocks when they changed. Approvals recorded before 0.2.0 have no binding and must be repeated.
- Task ids are validated everywhere (`[A-Za-z0-9][A-Za-z0-9._-]{0,127}`, no `..`).
- Guard-state directories are keyed by a hash of the canonical root and task (previous directories are not reused; per-task guard memory restarts).

Added
- Acceptance contract frozen at `taskrail new` (versioned, hashed; `taskrail contract show|freeze`); `run` refuses to dispatch when the success definition was edited.
- `taskrail verify` (`status`, `attest`, `packet`, `profiles`, `plan`), verification levels L1-L4, `--deliverable`, `--optional-check`, `--level`, `--consequential`, `--verification-plan`.
- Eight verification profiles (`taskrail/profiles.py`): tests, ci_commit (exact commit), numeric_recompute, outputs_complete, reconcile, artifact, sources, checkpoint.
- **Correct stop**: `--stop-condition`, `taskrail verify stop`, `verify attest --subject stop`; status `stopped` (exit 3), never approvable, never satisfies a dependency gate.
- Optional external sealing: `TASKRAIL_SEAL_DIR` and `TASKRAIL_SEAL_KEY` ([trust boundary](docs/TRUST_BOUNDARY.md)).
- `examples/verification_demo.py`, `bench/verification_bench.py` (23 synthetic cases, zero inference), documents `docs/VERIFICATION.md`, `docs/TRUST_BOUNDARY.md`, `docs/REVIEW_RECONCILIATION.md`.

Fixed (from the independent static review; see the reconciliation)
- Spend caps: the cap check and the reservation are one atomic step under the ledger lock; a guarded write fails closed if the lock cannot be taken; a crashed partial ledger line no longer corrupts the next row.
- Guard state: unreadable or wrong-shaped state fails closed instead of resetting limits; atomic saves; write-ahead intent for non-idempotent writes (an interrupted write halts as indeterminate instead of re-running).
- Audit ingestion: tolerant of unexpected JSON shapes, skips records over 8 MB, never reports log-derived model strings that are not identifier-like.
- File tool: more secret-name variants denied, reads bounded to 2 MB.
- Protected context: headings, list items and table rows are scanned; earlier reads are pruned only on identical content or a later write; the frozen contract is the authoritative obligation source.
- CI workflow: no duplicate runs on `audit`/`proof-lab` pointer branches; superseded runs are cancelled.

## Unreleased (earlier items)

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
