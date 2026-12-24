# Subagents, review and verification

## What the logs show and do not show

- **Shown:**
  - subagent deployments (Task/Agent tool calls);
  - worker tokens, separated into TaskRail-managed and unmanaged;
  - review calls, from TaskRail ledgers tagged `rev.*`.
- **Not shown:**
  - whether a worker's task succeeded;
  - false completion claims;
  - duplicate work.

  Ask the user for outcome records, or run a small controlled comparison. Do not guess.

## Principles

- **Never pay a model to establish what a test, compiler, schema check or proof checker can establish.** Our
  experiment 4 measured AI review arms costing 23-59% more per run, with no success gain over deterministic checks.
- **Keep semantic review where no executable check exists,** and keep every security check.
- **Delegation is economical only when a worker's bounded context costs less than the parent doing the step itself.**
  Do not recommend more subagents because the user already uses them.

## Interventions

| Intervention | TaskRail capability | Status |
|---|---|---|
| Executable acceptance check per worker task | TaskRail task spec `check_command` / proof gate | Available |
| Small context pack per worker | TaskRail bounded workers (`taskrail-router --mode bounded`) | VALIDATED on our benchmark only |
| Retry only the failed step | TaskRail lanes targeted retry | Available; savings not separately measured |
| Event-driven completion instead of polling | Runtime notifications | Native |
| Run natively when cheaper | none | Always an option |

## Experiment: native workers vs bounded workers with checks

Pick 10 representative worker tasks that have an executable check.

| Field | Design |
|---|---|
| Arms | Run each task both ways with the same model and the same check |
| Compare | USD per verified task, and success |
| Decide | Prefer the cheaper arm per verified task. If the difference is inside the noise, keep native |

Feed the results to `assess.py --comparison results.jsonl`. Each row is
`{"task": ..., "arm": "native"|"taskrail", "success": true|false, "usd": ...}`.
