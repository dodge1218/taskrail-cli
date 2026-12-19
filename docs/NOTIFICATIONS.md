# Notifications

TaskRail records local notification events as JSONL under:

```text
.taskrail/notifications.jsonl
```

Notification adapters are configured under:

```text
.taskrail/notification-adapters.json
```

Outbound delivery is disabled by default. `notifications emit --dry` is the normal inspection command and does not execute adapter commands.

## Events

Current local events include:

- `task_blocked`
- `task_proof_ready`
- `task_approval_waiting`
- `task_approved`
- `queue_dispatch_started`
- `queue_dispatch_completed`
- `queue_dispatch_proof_failed`
- `notification_emit_completed`

These events are local project state. They are useful for a terminal UI, a future background notifier, or a manually triggered adapter run.

## Adapter Registry

```bash
python3 -m taskrail.cli notifications add telegram --command "python3 scripts/send-telegram.py" --disabled
python3 -m taskrail.cli notifications list --json
```

Adapters have a name, command, enabled flag, creation timestamp, and optional note. Adding an adapter does not send anything.

## Dry Emit

```bash
python3 -m taskrail.cli notifications emit --dry
```

Dry emit returns the payload that would be sent to enabled adapters:

```json
{
  "dry": true,
  "since": null,
  "cursor": "event-cursor",
  "event_count": 3,
  "events": [],
  "event_cursors": [],
  "enabled_adapters": []
}
```

Use the cursor to render only newer events:

```bash
python3 -m taskrail.cli notifications emit --dry --since <cursor>
```

## Outbound Gate

Non-dry emission is refused unless policy explicitly allows it:

```bash
python3 -m taskrail.cli notifications emit
python3 -m taskrail.cli policy set --allow-outbound-notifications
python3 -m taskrail.cli notifications emit
```

When outbound emission is allowed, TaskRail sends the JSON payload to each enabled adapter command over stdin. Adapter commands run locally in the project directory with a 30 second timeout.

## Delivery Receipts

Policy-approved non-dry emission writes a local receipt under:

```text
.taskrail/notification-deliveries/<emit-id>/receipt.json
```

The receipt records:

- `created_at`
- `since`
- `cursor`
- `event_count`
- `enabled_adapters`
- `deliveries`

Each delivery row records the adapter name, return code, stdout, and stderr.

Delivery receipts prove what TaskRail attempted locally. They do not prove that a third-party service delivered a message.
