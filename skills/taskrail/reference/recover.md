# Recover, disable, roll back

| Symptom | Fix |
|---|---|
| `STOPPED: no account available` | `route_state.json` in the TaskRail home folder records each lane's cooldown and any authentication failure. A usage limit cools down until the reset time the provider gave. A lane that failed authentication is retried after 6 hours, or immediately after a successful run. |
| A daily token cap was reached | Wait for the reset at 00:00 UTC, or use another authorized account. Never raise a limit without approval. |
| The ledger is flagged unreliable | Malformed lines were moved to `*.quarantine.jsonl`. Inspect them; the rest of the ledger is intact. |
| Compression hid something you need | Open the full output under `.taskrail/outputs/<hash>.log`, or run without `--compress-output`. |
| Savings look wrong | `taskrail stats --cost` lists the receipts. `taskrail report --withdraw RECEIPT_ID` removes one. |

**Disable**
- Leave out `--compress-output`, `--task-class` or `--mode`; each turns that feature off.
- Run `taskrail report --share private` to stop all reporting.

**Roll back configuration**
- The router config is backed up as `~/.taskrail/router.json.bak-*`. Copy a backup back.

**Uninstall**
- `pip uninstall taskrail`. `~/.taskrail/` is left in place for you to delete or keep.
