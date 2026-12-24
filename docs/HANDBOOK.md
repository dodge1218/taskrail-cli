# Handbook

The details behind the [README](../README.md). Current measurements are in the [scoreboard](SCOREBOARD.md).

## Not sure where TaskRail can help?

Ask your agent to audit your existing workflow with **TaskRail Optimize** (optional). You get a personalized efficiency
assessment before anything changes:

> Audit my AI workflow using TaskRail Optimize. Identify where I am wasting computational resources and money.
> Recommend the three highest-value experiments. Do not change anything yet.

- **Local and read-only.** It needs no TaskRail install, and it may recommend keeping your current setup.
- **Setup:** see [`skills/taskrail-optimize/README.md`](../skills/taskrail-optimize/README.md).

## Day to day: install, measure, optionally share

1. **Install** and check what you have:
   - `python -m pip install -e .`
   - `taskrail help`, which lists the installed version, commands and capabilities.
2. **Optionally assess** your workflow before changing anything: `taskrail optimize`. It is read-only and makes no
   model calls.
3. **Run work on bounded workers:** `taskrail-router --task TASK.md --root REPO --mode bounded`.
4. **See savings:** `taskrail stats`, with `--weekly`, `--monthly`, `--lifetime` or `--cost`.
   - It reports a saving only against a baseline: a matched comparison, a baseline you approve, or your own manual
     figure.
   - Plain resource use is never called a saving.
   - Look back first with `taskrail-audit --period 30d` (also `7d`, `12m`, `ytd`, or `--from`/`--to`). It is read-only;
     past usage is consumption, not savings, and days with no records are reported as missing, not as zero.
5. **Optionally share:** `taskrail report` previews exactly what would be shared. Sharing is off by default.
   - `--share once --yes` shares this report.
   - `--share weekly` or `--share monthly` shares automatically.
   - `--share private` stops sharing.
   - No reporting server exists yet, so approved reports stay in a local outbox.

**Agent skills.** Copy [`skills/`](../skills/) folders into your runtime's skills folder.
- In Claude Code, type `/taskrail`, `/taskrail-optimize`, `/taskrail-stats`, `/taskrail-report` or `/taskrail-help`,
  or just ask, for example "How much has TaskRail saved me?".
- In OpenClaw `/taskrail` works too. In Codex, ask in plain language.
- **Before TaskRail is installed, `/taskrail` does nothing:** the agent may do the work without TaskRail, and Codex did so without
  saying it. TaskRail cannot prevent that. Add this to your request: *"If TaskRail is not available, stop and tell me."* An answer
  that names no TaskRail verdict did not use TaskRail.

**More:** [`docs/impact/METHODOLOGY.md`](impact/METHODOLOGY.md) explains the accounting and privacy rules;
[`docs/impact/BENCHMARK_CLAIMS.md`](impact/BENCHMARK_CLAIMS.md) lists the measured results with their limits.

## What problem does this solve?

Agent work fails in four quiet ways: **it is claimed done but is not** (a script returns exit 0 on incomplete data; CI is green for the previous commit), **it burns context** re-reading its own history, **it spends the wrong resource** (cash when a subscription had capacity), and **nobody can say afterwards what happened**. Reviewing every task by hand removes the point of having an agent. TaskRail makes the routine part automatic and the exceptional part visible.

Before and after, for a 20-case numerical job:

| | Without TaskRail | With TaskRail |
|---|---|---|
| Agent finishes, report script prints "OK", exit 0 | Orchestrator accepts; 3 cases silently missing | `taskrail verify` fails: *only 19 of 20 outputs; recomputed mean disagrees with the reported one* |
| Dependent task starts | On the unverified result | Blocked until the result is verified |
| Someone edits the summary after sign-off | Still "approved" | Approval is invalid: the file contents it was bound to changed (declared deliverables, or the whole workspace when none are declared) |
| Spend | Whatever the agent used | Reserved against a cap before each call, settled after, by who paid |

## How do you know the agent actually finished?

Real output of [`examples/verification_demo.py`](../examples/verification_demo.py) (synthetic data, no model, no cost; paths shortened). A worker runs 20 simulations; its reporting script prints `REPORT OK` and exits 0, but three cases produced no usable data:

```console
$ taskrail new "run 20 cases and report the mean energy" --deliverable summary.json \
    --check 'profile:outputs_complete:{"dir":"out","pattern":"case_*.json","expected":20}' \
    --check 'profile:numeric_recompute:{"raw":"results.csv","column":"energy","stat":"mean","reported":"summary.json","reported_key":"mean_energy","expected_rows":20}'
$ taskrail run --adapter shell --command "python sim.py"        # worker finishes, exit 0
$ taskrail verify
failed: mandatory check failed: outputs_complete - only 19 of 20 expected outputs found; mandatory check failed: numeric_recompute - raw data has 17 rows, expected 20 (incomplete)
next: correct (worker) - verification failed; bounded correction or stop          [exit 1]
$ taskrail approve --by you                                     # refused: verification failed
$ taskrail run ... ; taskrail proof --check-acceptance --strict
Verification: verified                                                              [exit 0]
$ taskrail approve --by you && taskrail gate publish
Gate passed for publish. Approval is recorded: task ..., approved by you at .... Trust: signed.   [exit 0]
# someone edits summary.json afterwards:
$ taskrail gate publish
Blocked publish: the approval no longer covers the current work (the bound files changed since approval; ...). Re-verify and approve again.   [exit 1]
```

A second case in the same demo: a green CI run exists, but for an older commit, so `ci_commit` rejects it as stale. The scenario is modelled on a *class* of failure; it reproduces no real incident, and TaskRail did not discover any historical one.

**How it works.** (1) At `taskrail new` the success definition (objective, mandatory/optional checks, deliverables, constraints, level) is frozen as a versioned contract. (2) TaskRail runs the checks itself, preferring primary evidence: [nine built-in profiles](VERIFICATION.md#profiles-taskrail-verify-profiles-for-the-full-declarations) recompute statistics from raw data, check output completeness, reconcile exports against sources, check the CI run for *exactly* this commit, and so on. (3) The result is `verified`, `failed`, `inconclusive` or `stopped` (a declared, evidenced reason to stop: missing authorization, conflicting instructions, escalation, refusal; never success, never approvable); each is bound to the contract and the deliverables, and goes stale if either changes. (4) Intelligence and attention are spent by exception: an independent assessment (L2/L3) or a human (L4) only when evidence is missing, conflicting or the action is consequential; merge/publish/submit **always** needs a human. Details: [docs/VERIFICATION.md](VERIFICATION.md).

**What this does not do.** It is not a sandbox, it does not know ground truth (a wrong check gives a wrong verdict), and a worker that can write `.taskrail/` can forge local evidence unless you [seal it outside the worker's reach](TRUST_BOUNDARY.md). Reward hacking is reduced, not prevented.

## How is it different from native subagents?

Native subagents (Claude Code, Codex, OpenClaw) give you parallel workers and, in some runtimes, context compaction. They do not give you an independent check that the work is correct, one ledger across providers, or an approval tied to evidence. TaskRail is the layer around them, not a replacement. We have **not** measured TaskRail against tuned native settings: for context reduction alone it has no demonstrated advantage over them ([decision report](DECISION_REPORT.md)). Its distinct parts are the verification contract, the cross-provider budget and the proof record.

| Capability | Standalone TaskRail (stdlib, any OS) | Needs something else |
|---|---|---|
| Contract, verification, profiles, approval binding, gates, spend ledger, routing, MCP server | yes | |
| Protection from a hostile worker | | OS isolation, a seal directory/key outside the worker's reach |
| Model-written review (L2/L3) | records and binds the verdict, builds the reviewer packet | a reviewer you run (the allocator chooses; not wired end to end) |
| Context reduction beyond bounded delivery | experimental, offline-replayed | a context engine (e.g. ContextClaw) or the runtime's own compaction |
| Subscription / provider usage | reads local usage records you point it at | the provider's own login and CLI |
| OpenClaw | MCP tools called by an OpenClaw agent end to end; budgeted parallel workers (reference) | OpenClaw 2026.12.16 tested; 2026.4.9's `codex-cli` backend did not forward MCP tools |

## Integrate with your workflow

- **Any agent:** point `--command` at it (`codex exec ...`, `claude -p ...`); TaskRail does not care which.
- **MCP:** `claude mcp add taskrail -- /full/path/.venv/bin/taskrail-mcp` or `codex mcp add taskrail -- /full/path/.venv/bin/taskrail-mcp`, then allow a worker and a check with `taskrail authorize`. Tools: `do, permission, stats, init, new, use, tasks, status, context, run, proof, review, gate`; `approve` is deliberately absent. [docs/MCP.md](MCP.md)
- **Your orchestrator's planning turn:** `taskrail verify plan` prints six questions (what is success, what evidence, what can be recomputed, what could mislead, what must stay invariant, what cannot be verified); save the answers with `taskrail new --verification-plan plan.json`. No extra model call; whatever you list as unverifiable is reported as *not covered*.
- **Existing tasks:** tasks created before 0.2.0 are frozen at first use. Behaviour changes are listed in the [CHANGELOG](../CHANGELOG.md): the default dependency gate is now `verified`, and `approve` refuses unverified work unless you pass `--accept-unverified --note "why"` (for inconclusive or stale work; a failed check is refused anyway).
- **Providers and cost:** `taskrail-onboard`, then `taskrail resources report`. TaskRail never stores provider credentials. [Resources](RESOURCES.md) · [Worker token use](WORKER_USAGE.md) · [Providers](PROVIDERS.md)

## Core capabilities

| Outcome | What you get | Status |
|---|---|---|
| Know it is done | Frozen acceptance contract, checks TaskRail runs itself, `verified / failed / inconclusive`, evidence bound to the exact files, nine verification profiles (including `discriminating`) | Alpha, tested |
| Human stays in control | Approvals are separate records bound to the verified state and to file contents; with a signing key, a gate accepts only approvals made by a key holder. The MCP server has no approve tool, and `approve` refuses to run inside anything TaskRail launched (a guard, not isolation: [trust boundary](TRUST_BOUNDARY.md)) | Alpha, tested |
| Survive interruptions | Interrupted-run detection, timeouts, per-account caps, re-runnable tasks | Alpha, tested |
| Route across providers | Free keys, subscription CLIs (Codex, Claude, Gemini), metered APIs, SSH workers; ordered lanes, caps, no silent paid fallback | Alpha, tested |
| Know what you spend | One ledger for metered, subscription, free and local usage, each value marked observed / calculated / reported / estimated / unavailable | Alpha, tested |
| Work with any agent | CLI and MCP (`taskrail-mcp`), independent conformance probe, used from Claude Code and Codex CLI | Alpha, tested |
| Cheaper context | Bounded context nodes, incremental history, guarded execution, interrupts, economic routing; protected-context ledger and failed-check recovery (`taskrail/protected.py`, offline replay only) | **Experimental, opt-in**; see the [scoreboard](SCOREBOARD.md) |
| Measure it yourself | Proof Lab benchmark standard | Alpha, tested |
| Fit the machine | Optional [Zen](https://github.com/dodge1218/zen) integration: a compatible `zen` on PATH is found automatically and consulted before local workers start (`TASKRAIL_ZEN=off` to opt out, `enforce` to defer and queue); `taskrail capacity` combines it with the token allowance | **Experimental**; Windows and Linux end-to-end tests |

## Architecture

![TaskRail system overview](diagrams/01-system-overview.png)

Green is implemented and independently verified; blue implemented but not yet verified; dashed amber planned or experimental; grey optional and not provisioned. The overview shows the proposed system **and its status at v0.2.0**: local inference endpoints and the model-assurance registry are planned. OpenShell was marked planned there and has since been used for every worker in the [OpenClaw demonstration](../examples/lanes/demo/README.md) and in the [comparison with and without it](../examples/openshell_assessment/README.md). More: [technical architecture](diagrams/02-technical-architecture.png), [deployment topology](diagrams/03-deployment-topology.png), editable Mermaid and SVG sources in [docs/diagrams](diagrams/), and [docs/ARCHITECTURE.md](ARCHITECTURE.md).

The rails (spec, checks, proof, gates) and the router (lanes, budgets) are separate: use the rails with any agent command, or the router to pick and meter inference lanes. TaskRail is **not** an OS sandbox or credential manager and does not control another agent's internal model loop.

## Providers and resource accounting

An API key, a prepaid subscription and an expiring credit balance are different resources, so TaskRail does not treat every token as new cash. Metered spend is reserved before a call and settled after it; subscription usage is recorded as observed tokens without pretending API list price is your bill; free capacity is tracked in its own windows. Claude Code and Codex usage can be ingested, duplicates reconciled and malformed records flagged.

```bash
taskrail-onboard                                   # configure lanes in ~/.taskrail/router.json (official provider logins only)
taskrail resources ingest --claude --codex
taskrail resources report --window rolling7 --format detailed
```

TaskRail never stores provider credentials or reads CLI auth tokens. [Resource accounting](RESOURCES.md) · [Providers](PROVIDERS.md)

## MCP and OpenClaw

```bash
claude mcp add taskrail -- /full/path/.venv/bin/taskrail-mcp     # Claude Code
codex mcp add taskrail -- /full/path/.venv/bin/taskrail-mcp      # Codex CLI (non-interactive runs also need the tool approved)
```

Tools: `do, permission, stats, init, new, use, tasks, status, context, run, proof, review, gate`; `approve` is deliberately absent. [docs/MCP.md](MCP.md)

**OpenClaw** ([details and limits](OPENCLAW.md)). Three levels, kept apart:

| Level | Status |
|---|---|
| **MCP tool access**: `openclaw mcp add taskrail --command /path/to/venv/bin/taskrail-mcp --cwd PROJECT` | **Demonstrated** on OpenClaw 2026.12.16: an agent created, ran and proved a task through the tools ([evidence](../integrations/openclaw/evidence/openclaw-taskrail-mcp-demo.json); 2 of 3 attempts failed on unclear tool schemas, since fixed). On 2026.4.9 the `codex-cli` backend did not forward the server |
| **Worker execution control**: an OpenClaw agent runs the TaskRail CLI to delegate, check and prove a task | **Demonstrated once** on OpenClaw 2026.4.9, prepaid Codex subscription, $0 marginal cash: acceptance check passed, usage recorded as subscription tokens, and a [completion receipt](evidence/openclaw-e2e-receipt.json) re-ran the check independently |
| **Budgeted parallel OpenClaw workers** (reference, [examples/lanes](../examples/lanes/)) | **Demonstrated once** end to end on 2026.12.16 with OpenShell-isolated workers |
| **Full runtime orchestration**: TaskRail steering OpenClaw's own model loop | **Not implemented** |

Prerequisites: a working OpenClaw install with its own provider login (TaskRail never touches OpenClaw's credentials). Tested: OpenClaw 2026.12.16 (and 2026.4.9 for CLI delegation). **ContextClaw**, the context-engine plugin, already plugs into OpenClaw's context-engine slot; TaskRail can ingest its receipts read-only (`taskrail resources ingest --contextclaw LEDGER`, unit-tested and dry-run on a real ledger). It is not yet part of an end-to-end demonstration, and receipts are not deduplicated against native CLI transcripts.

## Proof Lab: benchmark your own workload

Does TaskRail save tokens or money on *your* work without hurting quality? Compare conventional and TaskRail-assisted execution, measure tokens and cost **per verified success**, keep the evidence, and optionally share it.

```bash
taskrail-bench validate                                  # validate the committed results (a clone is enough)
python examples/proof_lab_demo.py                        # zero-cost, no model: runs two arms through the real pipeline
taskrail-bench summarize path/to/benchmark.json          # paired statistics for your own file
```

Real output of the zero-cost demo (a *demonstration*, not evidence of savings; the bounded arm misses a rule on purpose):

| arm | runs | verified success | tokens/run | tokens/verified success |
|---|---|---|---|---|
| baseline | 3 | 3/3 | 9,857 | 9,857 |
| bounded | 3 | 2/3 | 8 (-99.9%) | 12 (-99.9%) |

**Contribute a result:** copy the [one-prompt workflow](../benchmarks/PROMPT.md) into your coding agent; it runs a baseline arm and a TaskRail arm on tasks you choose, using your own accounts, and writes a sanitized, validated `benchmark.json`. Submit it by [pull request](../.github/PULL_REQUEST_TEMPLATE/benchmark.md) or the no-PR [issue form](https://github.com/dodge1218/taskrail-cli/issues/new?template=benchmark-result.yml). CI re-validates it and recomputes the stored numbers.

Honest statistics: runs are paired by task and repeat; success differences get a paired 95% interval and token/cost changes paired bootstrap intervals. A paired interval that includes 0 is *inconclusive*, never "equal"; "non-inferior" appears only for a margin declared before the runs. Cash, subscription tokens, free credit, compute and API-equivalent cost are never merged. Controlled studies, observational measurements and external replications live in separate folders and tables ([results](../benchmarks/RESULTS.md), [guide](../benchmarks/README.md)).

## Research results and limitations

The 798 controlled executions, negative results, frozen designs and raw data: [docs/RESEARCH.md](RESEARCH.md), [docs/research](research/), [bench/results](../bench/results/). Summary of what is *not* known: quality parity, production savings, latency, and how results transfer to other models and harnesses.
