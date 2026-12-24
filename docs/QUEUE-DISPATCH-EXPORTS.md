# Queue Dispatch Export Bundles

`taskrail queue dispatches export <dispatch-id-or-path>` packages one local dispatch receipt and its recorded evidence paths into a tarball under:

```text
.taskrail/exports/
```

Exporting never reruns adapters, proof, notifications, or queue planning. It first verifies the recorded paths, then writes a bundle and reports its SHA-256.

The bundle is a redacted copy (see [TRUST_BOUNDARY.md](TRUST_BOUNDARY.md)); the receipt and evidence on disk are not changed. `--raw` packs them as they are and must not be shared.

## Commands

```bash
python3 -m taskrail.cli queue dispatches export <dispatch-id-or-path>
python3 -m taskrail.cli queue dispatches export <dispatch-id-or-path> --json
python3 -m taskrail.cli queue dispatches exports list
python3 -m taskrail.cli queue dispatches exports show <export-path-or-filename>
python3 -m taskrail.cli queue dispatches exports prune --dry-run --keep 10
python3 -m taskrail.cli queue dispatches exports delete <export-path-or-filename> --confirm-delete
python3 -m taskrail.cli queue dispatches exports deletions list
python3 -m taskrail.cli queue dispatches exports deletions show <deletion-id-or-path>
python3 -m taskrail.cli queue dispatches exports deletions path <deletion-id-or-path>
```

`queue dispatches exports delete <export-path-or-filename> --confirm-delete` removes one named export tarball under `.taskrail/exports/`. It never deletes queue dispatch receipts. See `docs/EXPORT-CLEANUP-POLICY.md`.

## JSON Export Shape

The JSON command reports enough data to audit the package without opening it first:

```json
{
  "dispatch_id": "dispatch-...",
  "export_path": ".taskrail/exports/queue-dispatch-....tar.gz",
  "export_sha256": "hex...",
  "manifest_path": ".taskrail/exports/manifests/dispatch-....json",
  "included_count": 4,
  "included_files": [
    ".taskrail/queue-dispatches/dispatch-.../receipt.json",
    ".taskrail/task-artifacts/task-.../artifacts/run-.../run.json",
    ".taskrail/task-artifacts/task-.../artifacts/run-.../stdout.txt",
    ".taskrail/task-artifacts/task-.../artifacts/run-.../stderr.txt"
  ],
  "integrity": {
    "status": "pass",
    "missing_path_keys": []
  }
}
```

Dry dispatch receipts usually include only the receipt file. Configured dispatch receipts can include the receipt, run metadata, stdout, stderr, artifact directory files, and proof files when proof ran.

## Manifest Metadata

Each export includes a manifest with:

- `dispatch_id`
- `receipt_path`
- `integrity_status`
- `included_count`
- `included_files` (relative paths)
- `omitted_files` (binary files, links and secret-looking names, with the reason)
- `redacted` and `notice` (what was replaced and what cannot be caught)

The manifest gives a reader the audit index before they inspect the individual evidence files.

## Listing And Show

Use the local export index when you need to find a package later:

```bash
python3 -m taskrail.cli queue dispatches exports list --json
python3 -m taskrail.cli queue dispatches exports show <export-path-or-filename> --json
```

`exports list` returns newest-first export rows with path, filename, size, dispatch ID, and modified time. `exports show` reports the tarball SHA-256 and manifest metadata when present.

## Missing-Path Refusal

Export refuses to package stale receipts. If a receipt points at a missing recorded file such as `stdout_path`, export fails instead of creating a partial evidence bundle.

Use this before export when you want a direct integrity check:

```bash
python3 -m taskrail.cli queue dispatches verify <dispatch-id-or-path>
```

## Cleanup

Cleanup planning is dry-run only:

```bash
python3 -m taskrail.cli queue dispatches exports prune --dry-run --keep 10
```

The prune command reports kept and prunable export tarballs without deleting anything. Receipt files under `.taskrail/queue-dispatches/` are durable audit state and are not export-cleanup targets.

Single-export deletion is explicit:

```bash
python3 -m taskrail.cli queue dispatches exports delete <export-path-or-filename> --confirm-delete
```

Deletion is local-only and removes the export tarball, not the underlying receipt or evidence files.

Each deletion writes an audit receipt under `.taskrail/export-deletions/<deletion-id>/receipt.json` and appends `queue_dispatch_export_deleted` to `.taskrail/events.jsonl`. The receipt includes the deleted path, filename, dispatch id, SHA-256, size, deletion timestamp, and confirmation flag. See `docs/schemas/export-deletion.schema.json` for the receipt shape.

List deletion receipts when you need to audit past cleanup:

```bash
python3 -m taskrail.cli queue dispatches exports deletions list
python3 -m taskrail.cli queue dispatches exports deletions list --json
python3 -m taskrail.cli queue dispatches exports deletions show <deletion-id-or-path>
python3 -m taskrail.cli queue dispatches exports deletions show <deletion-id-or-path> --json
python3 -m taskrail.cli queue dispatches exports deletions path <deletion-id-or-path>
python3 -m taskrail.cli queue dispatches exports deletions path <deletion-id-or-path> --json
```

The deletion receipt commands are read-only. Listing reports deletion id, deleted export filename, dispatch id, deletion timestamp, and receipt path. Show reports the full stored receipt fields for one deletion id, receipt path, or deletion receipt directory. Path prints only the resolved deletion receipt path by default for script use.
