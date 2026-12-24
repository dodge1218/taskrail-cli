# How a worker reports its token use

TaskRail starts every worker with the variable `TASKRAIL_USAGE_FILE`: the path of a JSON file for this run. A worker that uses a model writes how many tokens it used. TaskRail reads the file when the run ends.

| What the worker does | What TaskRail shows |
|---|---|
| writes `{"tokens": 1234}` | `1234 of 5000 (measured)` |
| writes `{"tokens": 0}` | `0 of 5000 (measured)`: the worker says that it used no model tokens |
| writes nothing | `not reported`: the use is unknown. It is never shown as 0 |
| writes a number that cannot be true, or no valid JSON | the report is rejected; on a task with `--max-tokens` the rest of the budget counts as used |
| is stopped or interrupted after a report | `at least 1234` |

A task total is `at least N` as soon as one of its runs did not report everything. `taskrail status`, `proof` and `review` show it. In JSON (`status --json`, `proof.json`) `usage.tokens` is `null` when nothing is known, and `usage.complete` is `false` when the number is a lower bound.

**An unreported run is not counted against `--max-tokens`** (it does use up `--max-usd`, see below). The time limit still applies. If a budget must hold, use a worker that reports.

## Workers that report by themselves

- `taskrail-router`: after every call.
- `taskrail-usage-wrap --format claude|codex|openclaw -- <command>`: reads the usage from the output of the CLI.

## Limits: tokens and dollars

`taskrail new ... --max-tokens N --max-usd N` limits all worker runs of a task together. `taskrail budget` shows what is used; `taskrail budget --max-usd N` (a person only) sets a new total. Without `--max-usd` a task has no dollar limit.

If you allow $4 and the work needs $5:

| Worker | When the limit is checked | What happens |
|---|---|---|
| `taskrail-router` (API key) | before every call, against the largest possible output of that call | it stops before the call that may not fit, usually a little **below** $4. With web search it asks the provider for at most 5 searches a call and reserves their fee; a provider that ignores this can go over. The input of a call is estimated, so a call can still cost more than was reserved for it |
| `taskrail-usage-wrap --format claude` | after every call | it is stopped **after** the call that passes $4: the overshoot is up to that call, plus any call already sent |
| `--format codex`, `--format openclaw` | when the turn ends | the run is **not** stopped: it can use the whole $5 or more. The next run is refused |
| any other command | never: `run` says so before it starts | it is not stopped. If it reports a cost, that counts. |
| a worker that reports nothing | never | its cost is unknown. The rest of the dollar limit is treated as used, so the next run is refused. The same holds for a CLI worker that is cut off, for example by the time limit |

So `--max-usd` is not a guarantee for a CLI worker. For a hard limit use a spending limit at the provider. The time limit (`--max-minutes`) stops every worker.

After a stop, the files the worker had changed stay in the project, unverified; `taskrail proof --check-acceptance --strict` shows what works. Passing a limit is shown as `OVER BUDGET: ...` next to the verdict (JSON: `over_budget`). It does not make correct work wrong.

**What a dollar amount means.** Reported tokens x a price table, never an invoice. The text says which it is:

- *billed to an API key*: the provider bills it, and its invoice decides;
- *not billed: covered by a subscription*: what the tokens would cost at list price. It counts against `--max-usd` all the same;
- *whether it was billed is not known*: a CLI for which nobody said how it is paid. Say it with `taskrail-usage-wrap --billing api` or `--billing subscription`;
- *as stated by the worker*: a script wrote `"usd"` into its usage file itself. It counts against `--max-usd`; TaskRail does not check it;
- *not known*: no token count, no price for the model, or only a total without input and output (they have different prices). Never shown as $0.

Prices come from `usd_per_1m` in your `router.json`, then from the reference list in `taskrail/audit.py` (Claude list prices of 2026-11; its cache-write prices are assumptions). For a CLI worker, higher prices for very long prompts are not included. With `--max-usd`, `taskrail-usage-wrap` starts only a model that is named (`--model`, or in the command; OpenClaw names it itself, at the end) and has a price, and only if what is left pays for 5,000 input tokens.

## A script

A script that uses no model can say so. A script that calls a model adds up the provider's numbers.

```sh
echo '{"tokens": 0}' > "$TASKRAIL_USAGE_FILE"                                # sh
```
```bat
echo {"tokens": 0}> "%TASKRAIL_USAGE_FILE%"
```
```python
import json, os
total = {"tokens": 1300, "input": 1200, "cached": 900, "cache_write": 100, "output": 100}
with open(os.environ["TASKRAIL_USAGE_FILE"], "w", encoding="utf-8") as f:
    json.dump(total, f)
```

Only `tokens` is required, and `tokens` = `input` + `output`. `input` holds **all** input tokens; `cached` (cache reads) and `cache_write` are parts of `input`, so do not add them again. OpenAI reports input this way. Anthropic reports fresh input, cache reads and cache writes separately: add the three for `input`.

A script that starts `taskrail-router` or `taskrail-usage-wrap` several times, for example in a retry loop, needs to do nothing: each one adds its use to the file, and later ones get only what is left of the limit. Do not overwrite the file after them. 

Workers of one run share its `--max-tokens`, also when they run at the same time. The router reserves each call before it sends it. How much a CLI worker will use is not known in advance, so `taskrail-usage-wrap` and the CLI accounts of the router reserve all that is left; another worker started meanwhile is refused with exit code 3. To run several at once, give each its share: `taskrail-usage-wrap --max-tokens 20000 --format codex -- ...` (and `--max-usd` if the task has a dollar limit). What is not used is free again when the count arrives. If no count arrives, the reservation stays until the run ends. A worker started by another one lives on the reservation of that one.

A CLI account whose command is `taskrail-usage-wrap` reports by itself, so the router reserves nothing for it. If the wrapper is hidden inside a script, say so in the account: `"usage_format": "self"`.
