# Migrating from 0.2.0 to 0.2.1

No state files need converting. Four things behave
differently, each because the earlier behaviour could not be relied on.

## 1. Approvals must be made again
An approval is now a separate record (`.taskrail/verifications/<task>.approval.json`) that is hashed, signed when a key is
configured, and sealed when a seal directory is configured. `taskrail gate` and the `approved` dependency gate decide from
that record only.

- An approval recorded by 0.2.0 or earlier has no such record. The gate blocks with *"this approval was recorded by an
  older TaskRail that did not sign approvals"*.
- **What to do:** review the work and run `taskrail approve` again for each task you still need to gate.
- `reject` and `revise` withdraw the approval record.
- `taskrail gate` takes `--task ID`, checks the named (or active) task, and prints the task, approver and trust level.

## 2. Tasks without `--deliverable` are bound to the whole workspace
Before, a task that declared no deliverables was not bound to any file: editing its output after approval went unnoticed.
Now every file in the workspace is bound (except `.taskrail`, version-control folders and common tool caches; the list is
in `docs/TRUST_BOUNDARY.md`).

- A verification recorded by 0.2.0 for such a task is reported stale: *"this verification predates content binding"*.
  **What to do:** run `taskrail verify` (or `taskrail proof --check-acceptance`), then approve again.
- Any file change after verification makes it stale. If that is too broad, declare the outputs:
  `taskrail new ... --deliverable path` (existing task: edit the task's `deliverables`, then `taskrail contract freeze`).
- Workspaces over 10,000 files or 256 MiB are not hashed; such a task is `inconclusive` until deliverables are declared
  or the limits are raised (`TASKRAIL_BIND_MAX_FILES`, `TASKRAIL_BIND_MAX_MB`).
- Tasks that already declare deliverables keep their verification; only their approval must be made again.
- MCP: `taskrail_new` accepts `deliverable`.
- Git hooks, `.git/info/attributes` and the Git configuration (except which configured remote a branch tracks) are part of that binding: adding a
  hook or changing a remote after approval makes the approval stale. `taskrail approve` lists the directories it does not cover.
- With a seal directory, only the newest sealed contract is accepted. If its file is gone, or an older version was restored, `run`,
  `verify` and `gate` refuse; `taskrail contract freeze` from the key holder's account accepts the current one deliberately.
- A declared directory that contains a link to a directory outside the workspace counts as missing.

## 3. Launched processes inherit less
- `TASKRAIL_SEAL_KEY`, `TASKRAIL_SEAL_KEY_FILE` and `TASKRAIL_SEAL_DIR` are removed from every worker, acceptance check,
  profile command, tool command, notification hook and subscription lane. If a script of yours relied on a worker or
  check running `taskrail verify` with the key, run that step from your own shell instead.
- Commands chosen by a model (the router's `run` tool) no longer receive secret-named variables (`*API_KEY`, `*TOKEN`,
  `*SECRET`, `*PASSWORD`, `*CREDENTIALS`, `*ACCESS_KEY`). Exempt a name with `TASKRAIL_ENV_KEEP=NAME,NAME`.
- Workers and checks still receive your other variables. Set `TASKRAIL_SCRUB_ENV=1` to remove secret-named variables
  from them as well.
- `taskrail approve`, `taskrail reject`, `taskrail verify attest` and `taskrail contract freeze` refuse to run when `TASKRAIL_CONTEXT` is
  set (inside a worker, check, tool command, hook or the MCP server).
- `TASKRAIL_SEAL_KEY` must now be at least 16 bytes, like the key file; a shorter one is refused.
- New: `TASKRAIL_SEAL_KEY_FILE=/path/to/key` reads the signing key from a file (at least 16 bytes).

## 4. Runs end when they end
- When a worker or an acceptance check times out **or exits**, every process it started is stopped. A worker that
  starts a server on purpose and expects it to keep running needs `TASKRAIL_KEEP_BACKGROUND=1` in the shell that runs
  `taskrail`. Tool commands run by the router keep their background processes unless they time out.
- A worker usage report that cannot be true (negative, fractional, not a number) is rejected, and on a task with
  `--max-tokens` the remaining budget is treated as used. Raise the budget after review to continue.
- A spend-ledger row with a negative or non-numeric amount is quarantined and the ledger is flagged; paid lanes stop
  until it is reviewed (`python -m taskrail.ledgerio accept LEDGER --note ... --haircut-usd N`).

## Unchanged
Task files, contracts, the proof packet layout, exit codes of `verify`, the MCP tool names, and `ci_commit` with
`runs_json` (it still passes; its evidence now says the source is a workspace file; add `require_live` to refuse that).
`ci_commit` with `repo=` now works (it never could pass before).
