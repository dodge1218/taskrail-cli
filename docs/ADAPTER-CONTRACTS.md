# TaskRail Adapter Contracts

TaskRail adapters are command boundaries. They are not credential stores and they do not silently call external APIs.

## Contract

An adapter must provide:

- `name`: stable adapter label.
- `command`: command TaskRail may execute.
- `timeout`: inherited from the task budget.
- `stdout`: written to `.taskrail/artifacts/<run-id>/stdout.txt`.
- `stderr`: written to `.taskrail/artifacts/<run-id>/stderr.txt`.
- `run metadata`: written to `.taskrail/artifacts/<run-id>/run.json`.

Model adapters should consume a TaskRail input bundle:

- `.taskrail/bundle/manifest.json`
- `.taskrail/bundle/prompt.md`

Create the bundle:

```bash
taskrail bundle create
taskrail bundle check
taskrail bundle show
```

The bundle includes the task path, context manifest path, budget, stop conditions, acceptance checks, and proof requirements.

Install credential-free dry templates:

```bash
taskrail adapters template codex --dry --install
taskrail adapters template gemini --dry --install
taskrail adapters template local-agent --dry --install
```

Live templates are disabled by default. Enable them explicitly:

```bash
taskrail policy set --allow-live-adapter-templates
```

Installing a live template writes an activation receipt:

```bash
taskrail adapters template codex --install
taskrail adapters list --json
```

Receipts live under `.taskrail/adapter-activations/` and record adapter name, command, current policy, bundle manifest hash, timestamp, and a credentials-stay-outside-TaskRail reminder.

TaskRail classifies the result:

- exit code `0` with output: `checkpointed`.
- exit code `0` with no output: `idle`, then `looping` after the configured no-progress limit.
- nonzero exit code: `blocked`.
- timeout: `killed`.

## Shell Adapter

`shell` is the explicit one-off escape hatch. It is useful for local verification but should be disabled in stricter runs:

```bash
taskrail policy set --disallow-shell-adapter
```

When shell is disabled, use named adapters from `.taskrail/adapters.json`.

## Codex Adapter Boundary

Expected shape:

```bash
taskrail adapters add codex --command "codex exec --full-auto < .taskrail/bundle/prompt.md"
```

Rules:

- TaskRail should pass task/context/proof requirements through files or stdin.
- Codex auth stays outside TaskRail.
- TaskRail records stdout/stderr and run metadata only.
- No publish, merge, or submit action is allowed without `taskrail gate`.
- Dry template: reads `.taskrail/bundle/prompt.md` and prints a local preview.

## Gemini Adapter Boundary

Expected shape:

```bash
taskrail adapters add gemini --command "gemini --prompt-file .taskrail/bundle/prompt.md"
```

Rules:

- Gemini credentials stay in the user's existing environment.
- TaskRail does not write credentials.
- Proof is produced by TaskRail after the adapter run, not trusted from model text alone.
- Dry template: reads `.taskrail/bundle/prompt.md` and prints a local preview.

## Local-Agent Adapter Boundary

Expected shape:

```bash
taskrail adapters add local-agent --command "local-agent run --task .taskrail/bundle/manifest.json"
```

Rules:

- Local-agent workspace state remains external.
- TaskRail treats local-agent as a worker command.
- TaskRail owns task state, proof state, approval state, and export bundles.
- Dry template: reads `.taskrail/bundle/manifest.json` and prints task identity.

## Non-Goals

- No hidden background workers.
- No credential management.
- No automatic external submission.
- No bypass around human approval gates.
