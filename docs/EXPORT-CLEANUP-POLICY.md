# Export Cleanup Policy

TaskRail export cleanup is conservative by default.

Queue dispatch export bundles live under `.taskrail/exports/` and are derived artifacts. Queue dispatch receipts live under `.taskrail/queue-dispatches/` and are durable audit records. The bundles are redacted copies, unless made with `--raw`: delete raw bundles when they are no longer needed.

## Current Behavior

Supported:

```bash
taskrail queue dispatches exports list
taskrail queue dispatches exports show <export-path-or-filename>
taskrail queue dispatches exports prune --dry-run --keep <n>
taskrail queue dispatches exports delete <export-path-or-filename> --confirm-delete
```

The delete command removes one single named export tarball only. It does not remove queue dispatch receipts, task artifacts, proof files, notification events, or queue state.

Each deletion writes a local receipt under:

```text
.taskrail/export-deletions/<deletion-id>/receipt.json
```

The receipt records the deleted export path, filename, dispatch id, SHA-256, size, deletion timestamp, and confirmation flag. TaskRail also appends a `queue_dispatch_export_deleted` row to `.taskrail/events.jsonl`.

Deletion receipts can be listed without touching exports or receipts:

```bash
taskrail queue dispatches exports deletions list
taskrail queue dispatches exports deletions list --json
taskrail queue dispatches exports deletions show <deletion-id-or-path>
taskrail queue dispatches exports deletions show <deletion-id-or-path> --json
taskrail queue dispatches exports deletions path <deletion-id-or-path>
taskrail queue dispatches exports deletions path <deletion-id-or-path> --json
```

## Delete Policy

Deletion follows these rules:

- Delete export tarballs only, never queue dispatch receipts.
- Require explicit `--confirm-delete`.
- Refuse broad cleanup without a concrete keep count or explicit export path.
- Keep deletion local-only under `.taskrail/exports/`.
- Never rerun adapters, proof, notifications, or queue planning as part of cleanup.
- Use `exports prune --dry-run --keep <n>` before bulk cleanup decisions.
- Preserve deletion receipts under `.taskrail/export-deletions/`.

Receipt files under `.taskrail/queue-dispatches/` are audit state. Export cleanup must not remove them.
