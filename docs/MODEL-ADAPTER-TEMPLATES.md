# Model Adapter Templates

TaskRail has built-in model adapter templates for:

- `codex`
- `gemini`
- `local-agent`

Templates write commands into `.taskrail/adapters.json`. They do not store credentials. Model CLI authentication stays in the user's normal environment.

## Bundle Requirement

Model adapters require an input bundle before they run:

```bash
python3 -m taskrail.cli bundle create
python3 -m taskrail.cli bundle check
python3 -m taskrail.cli bundle show
```

Required files:

```text
.taskrail/bundle/manifest.json
.taskrail/bundle/prompt.md
```

If either file is missing, `run --adapter codex`, `run --adapter gemini`, `run --adapter local-agent`, and non-dry queue dispatch with those adapters refuse and point back to `taskrail bundle create`.

## Dry Templates

Dry templates install local preview commands. They read the bundle and print local output only.

```bash
python3 -m taskrail.cli adapters template codex --dry --install
python3 -m taskrail.cli adapters template gemini --dry --install
python3 -m taskrail.cli adapters template local-agent --dry --install
python3 -m taskrail.cli adapters list
```

Dry template behavior:

- `codex`: previews `.taskrail/bundle/prompt.md`
- `gemini`: previews `.taskrail/bundle/prompt.md`
- `local-agent`: previews task identity from `.taskrail/bundle/manifest.json`

## Live Template Gate

Non-dry template installation is disabled by default:

```bash
python3 -m taskrail.cli adapters template codex
```

Enable it explicitly:

```bash
python3 -m taskrail.cli policy set --allow-live-adapter-templates
python3 -m taskrail.cli adapters template codex
python3 -m taskrail.cli adapters template codex --install
```

Live template commands:

```text
codex: codex exec --full-auto < .taskrail/bundle/prompt.md
gemini: gemini --prompt-file .taskrail/bundle/prompt.md
local-agent: local-agent run --task .taskrail/bundle/manifest.json
```

Installing a live template does not run the model. It only stores the adapter command.

## Activation Receipts

Non-dry template installs write activation receipts under:

```text
.taskrail/adapter-activations/
```

The receipt schema is documented in:

```text
docs/schemas/adapter-activation.schema.json
```

Receipts include:

- `created_at`
- `adapter`
- `command`
- `policy`
- `bundle_manifest_path`
- `bundle_manifest_sha256`
- `credentials_reminder`

Use `adapters list --json` to find the activation receipt path after install.

## Run Pattern

Recommended local sequence:

```bash
python3 -m taskrail.cli context --repo .
python3 -m taskrail.cli bundle create
python3 -m taskrail.cli adapters template codex --dry --install
python3 -m taskrail.cli adapters readiness codex
python3 -m taskrail.cli run --adapter codex
python3 -m taskrail.cli proof
python3 -m taskrail.cli gate publish
```

`gate publish` still blocks until a proof packet exists and a human approval, signed with a key and covering declared deliverables, is recorded.
