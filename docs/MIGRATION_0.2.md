# Migrating from 0.1.0 to 0.2.0

0.2.0 changes what "done" means. Everything below is intentional; none of it needs a code change unless you scripted `approve`, relied on a proof packet to unblock a dependent task, or treated `taskrail proof --strict` as a pass without acceptance checks.

| 0.1.0 behavior | 0.2.0 behavior | What to do |
|---|---|---|
| A dependent task could start once its dependency had a proof packet (gate `proof_ready`). | Default gate is **`verified`**: the dependency needs a fresh `verified` result from TaskRail's own checks. | Give foundation tasks at least one mandatory acceptance check (`--check-command ...` or a `profile:` check) and run `taskrail proof --check-acceptance --strict` (or `taskrail verify`). To restore the old behavior: `taskrail policy set --dependency-gate proof_ready`. |
| `taskrail approve` approved any task with a proof packet and no failing check. | Refuses `failed` verification outright. `inconclusive` or stale verification needs `--accept-unverified --note "why"`, recorded as a human decision (`accepted_unverified: true`). A `stopped` task can never be approved. | Run `taskrail verify` before approving; in scripts that approved unconditionally, add the flag only where a human really accepts unverified work. |
| `proof --strict` passed on a task with no checks run. | Strict requires `verified`. A mandatory manual criterion is `inconclusive`, never a pass. | Mark advisory criteria with `--optional-check`. |
| Approval recorded a status only. | Approval is **bound** to the contract, deliverable digests and policy. `taskrail gate` blocks if any changed. Approvals made before 0.2.0 carry no binding and are rejected. | Re-approve after verifying. |
| The task definition could be edited freely. | The success definition is **frozen** at `taskrail new`. Editing objective, checks, constraints, deliverables or limits makes `taskrail run` refuse until you re-freeze deliberately. | `taskrail contract freeze` (creates a new contract version and makes old verification stale). Tasks created before 0.2.0 are frozen at first use. |
| Task ids unrestricted. | `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`, no `..`. | Rename ids that used other characters. |
| Guard state under a label-derived directory. | Keyed by a hash of root and task; a previous directory is not reused (per-task guard memory restarts). | None. |

New, optional: `taskrail verify` (+ `status`, `attest`, `packet`, `profiles`, `plan`, `stop`), `taskrail contract`, `--deliverable`, `--optional-check`, `--level L1..L4`, `--consequential`, `--verification-plan`, `--stop-condition`, eight verification profiles, `TASKRAIL_SEAL_DIR` / `TASKRAIL_SEAL_KEY`.

Compatibility: CLI and MCP tool names are unchanged; the MCP server still exposes no `approve`. Exit codes of `taskrail verify`: 0 verified, 1 failed, 2 inconclusive, 3 stopped (correct stop).
