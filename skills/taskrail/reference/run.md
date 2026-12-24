# Run work on bounded workers

`taskrail-router --task TASK.md --root REPO [options]` runs one task. The model works only through the router's tools,
and every call is written to the spend ledger.

**Context modes** (`--mode`)
- `bounded`: a fresh, small context on every turn. This is the cheapest in measured runs.
- `compact`, `incremental`: in between.
- `long`: one growing session. This is the baseline.
- `native`: the provider's own agent.

**Cost and model options**
- `--task-class routine|basic|standard|intense`: picks the tier, reasoning effort and turn limit from `task_classes`
  in router.json. A line `priority: routine` at the top of TASK.md does the same.
  - `routine` is for read-only work (indexing, extraction, log parsing, dependency maps, receipt totals). It runs on
    the cheap tier (Haiku 5.5 on Anthropic accounts) and refuses `write_file`. Shell commands are not sandboxed.
- `--accept-cmd "CMD"`: runs a deterministic check after the task. If it fails on a cheaper tier and the class (or
  `--escalate-tier`) names a stronger one, the task reruns once on that tier. Exit code 4 means still not accepted.
- `--compress-output`: long command output is compressed before the model sees it.
  - Errors, warnings, file:line locations and test summaries stay verbatim.
  - The full output is saved under `.taskrail/outputs/`.

**Acceptance**
- Write a check script, for example `check.py` or the test command.
- Run it after the worker finishes. The worker's own claim of success does not count (see verify.md).

**Cache economics**
- A long session re-reads its whole context on every call, at the cache-read price.
- A fresh session pays once to write a small prefix.
- Bounded workers win when the context grows large. For short tasks, native is often cheaper.
