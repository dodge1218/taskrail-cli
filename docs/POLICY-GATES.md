# Policy Gates

TaskRail policy lives in:

```text
.taskrail/policy.json
```

Inspect it with:

```bash
python3 -m taskrail.cli policy show
python3 -m taskrail.cli policy show --json
python3 -m taskrail.cli policy explain
python3 -m taskrail.cli policy explain --json
```

`policy show` prints configured defaults. `policy explain` combines policy with the current proof packet so you can see why approval is blocked.

## Defaults

Current defaults are conservative around outbound or shared-state actions:

```text
required_acceptance_passes: 0
allow_pending_manual_checks: true
allow_shell_adapter: true
allow_live_adapter_templates: false
dependency_gate: proof_ready
allow_outbound_notifications: false
allow_queue_dispatch: false
```

## Gates

Shell adapter:

- default: allowed
- command: `python3 -m taskrail.cli policy set --disallow-shell-adapter`
- effect: blocks the built-in one-off `shell` adapter and requires named configured adapters

Live adapter templates:

- default: disabled
- command: `python3 -m taskrail.cli policy set --allow-live-adapter-templates`
- effect: allows non-dry Codex, Gemini, or local-agent template installation and writes an activation receipt

Queue dispatch:

- default: disabled
- command: `python3 -m taskrail.cli policy set --allow-queue-dispatch`
- effect: allows non-dry queue dispatch only after an explicit configured adapter is present

Outbound notifications:

- default: disabled
- command: `python3 -m taskrail.cli policy set --allow-outbound-notifications`
- effect: allows `notifications emit` to execute enabled local notification adapter commands

Dependency gate:

- default: `proof_ready`
- strict option: `python3 -m taskrail.cli policy set --dependency-gate approved`
- effect: dependent tasks wait for dependencies to reach proof-ready or explicit approval; the strict option requires approval

Proof policy:

- `required_acceptance_passes` sets how many executable acceptance checks must pass
- `allow_pending_manual_checks` controls whether unresolved manual checks can still pass proof policy

Example:

```bash
python3 -m taskrail.cli policy set --required-acceptance-passes 1
python3 -m taskrail.cli policy set --disallow-pending-manual-checks
```

## Approval Gates

Policy gates do not replace human approval.

Protected actions still require a proof packet and recorded approval:

```bash
python3 -m taskrail.cli gate merge
python3 -m taskrail.cli gate publish
python3 -m taskrail.cli gate submit
python3 -m taskrail.cli approve --by reviewer
```

`gate publish` and `gate submit` also require declared deliverables (`taskrail new ... --deliverable PATH`) and an approval signed with a key (`TASKRAIL_SEAL_KEY_FILE`). `gate publish --file PATH` (repeatable) checks that exactly what you are about to publish was approved. See [TRUST_BOUNDARY.md](TRUST_BOUNDARY.md).

`queue dispatch --proof` can run proof and record proof status, but it does not approve the task. Human approval remains the final step before merge, publish, submit, or shared project state changes.

## Safe Pattern

Use the smallest gate change needed:

```bash
python3 -m taskrail.cli policy show
python3 -m taskrail.cli policy explain
python3 -m taskrail.cli policy set --allow-queue-dispatch
python3 -m taskrail.cli policy show
```

Then run the specific command you intended. Avoid enabling outbound notifications, queue dispatch, and live templates at the same time unless the task explicitly needs all three.
