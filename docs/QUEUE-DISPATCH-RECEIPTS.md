# Queue Dispatch Receipts

`taskrail queue dispatch --dry-run --json` and policy-approved `taskrail queue dispatch --json` write a receipt under:

```text
.taskrail/queue-dispatches/<dispatch-id>/receipt.json
```

The JSON envelope is defined by:

```text
docs/schemas/queue-dispatch.schema.json
```

Receipts are local evidence records. They tell you which task was selected, which adapter mode ran, where the queue plan came from, what artifact paths were produced, and whether proof was requested.

## Dry Dispatch

A dry dispatch never executes an external configured adapter. It runs the dry worker path and records a receipt like:

```json
{
  "status": "completed",
  "selected_task_id": "task-...",
  "goal": "verify one bounded task",
  "worker_role": "builder",
  "adapter_mode": "dry-run",
  "expected_adapter": {
    "name": "local-marker",
    "configured": false,
    "command": null
  },
  "return_code": 0,
  "artifact_path": null,
  "run_meta_path": null,
  "stdout_path": null,
  "stderr_path": null,
  "proof_requested": false,
  "proof_ran": false,
  "proof_path": null,
  "proof_policy_status": null,
  "approval_status": "pending",
  "proof_next_hint": "Run: taskrail proof ...",
  "plan_path": ".taskrail/queue-plan.json",
  "will_execute_external_adapter": false,
  "final_return_code": 0,
  "receipt_path": ".taskrail/queue-dispatches/dispatch-.../receipt.json"
}
```

## Configured Dispatch

A configured dispatch is only allowed after `taskrail policy set --allow-queue-dispatch` and an explicit adapter configuration. It records command provenance and run artifact paths:

```json
{
  "status": "completed",
  "selected_task_id": "task-...",
  "goal": "verify one bounded task",
  "adapter_mode": "configured-adapter",
  "adapter_name": "local-marker",
  "command_source": ".taskrail/adapters.json",
  "return_code": 0,
  "artifact_path": ".taskrail/task-artifacts/task-.../artifacts/run-...",
  "run_meta_path": ".taskrail/task-artifacts/task-.../artifacts/run-.../run.json",
  "stdout_path": ".taskrail/task-artifacts/task-.../artifacts/run-.../stdout.txt",
  "stderr_path": ".taskrail/task-artifacts/task-.../artifacts/run-.../stderr.txt",
  "proof_requested": false,
  "proof_ran": false,
  "proof_path": null,
  "proof_policy_status": null,
  "plan_path": ".taskrail/queue-plan.json",
  "will_execute_external_adapter": true,
  "receipt_path": ".taskrail/queue-dispatches/dispatch-.../receipt.json"
}
```

## Proof Fields

`taskrail queue dispatch --proof --json` runs strict proof only after the dispatch succeeds. The receipt then records:

- `proof_requested: true`
- `proof_ran: true`
- `proof_return_code`
- `proof_path`
- `proof_policy_status`
- `proof_failing_check_count`

Proof does not approve the task. A human still has to run `taskrail approve` before `gate merge`, `gate publish`, or `gate submit` can pass; publish and submit also need declared deliverables and a signed approval.

## Path Helpers

Use these local commands to inspect or package a receipt without rerunning the adapter:

```bash
python3 -m taskrail.cli queue dispatches artifacts <dispatch-id-or-path>
python3 -m taskrail.cli queue dispatches verify <dispatch-id-or-path>
python3 -m taskrail.cli queue dispatches export <dispatch-id-or-path>
```

`queue dispatches verify` checks recorded `receipt_path`, `artifact_path`, `stdout_path`, and `stderr_path` values when they exist. `queue dispatches export` refuses to package a receipt if recorded paths are missing.
