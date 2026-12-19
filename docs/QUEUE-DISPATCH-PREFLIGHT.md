# Queue Dispatch Preflight

`taskrail queue dispatch --preflight` checks the first planned runnable queue task before any worker run.

Use it when you want to know whether a non-dry queue dispatch is ready without running the dry-run worker, a configured adapter, proof, or notifications.

```bash
python3 -m taskrail.cli queue dispatch --preflight
python3 -m taskrail.cli queue dispatch --preflight --json
```

## What It Writes

Preflight rebuilds the local queue and one-item dry queue plan:

- `.taskrail/queue.json`
- `.taskrail/queue-plan.json`

Preflight does not write a queue dispatch receipt under `.taskrail/queue-dispatches/`.

## Ready JSON Shape

The JSON envelope is defined by:

```text
docs/schemas/queue-dispatch-preflight.schema.json
```

Important fields:

```json
{
  "ready": true,
  "would_dispatch": true,
  "selected_task_id": "task-...",
  "expected_adapter": {
    "name": "local-adapter",
    "configured": true,
    "command": "..."
  },
  "adapter_readiness": {
    "ready": true,
    "blocking_reasons": []
  },
  "context": {
    "available": true,
    "path": ".taskrail/task-artifacts/task-.../context.json"
  },
  "proof_requirement": "proof_packet",
  "plan_path": ".taskrail/queue-plan.json",
  "source_queue_path": ".taskrail/queue.json",
  "blocking_reasons": []
}
```

## Common Blockers

- `queue dispatch is disabled by policy`
- `queue dispatch requires a named configured adapter`
- `model adapter input bundle is missing`
- `context manifest is missing`
- `no planned runnable tasks`

Blocked preflight returns nonzero and still does not run workers, proof, notifications, or write dispatch receipts.
