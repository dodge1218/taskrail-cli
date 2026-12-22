# TaskRail

**Your agent says the work is done. TaskRail checks.**

[![release](https://img.shields.io/github/v/release/dodge1218/taskrail-cli)](https://github.com/dodge1218/taskrail-cli/releases)
[![tests](https://github.com/dodge1218/taskrail-cli/actions/workflows/test.yml/badge.svg)](https://github.com/dodge1218/taskrail-cli/actions/workflows/test.yml)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![maturity](https://img.shields.io/badge/maturity-alpha-orange)
[![Listed in ToolIndex](https://toolindex.org/badges/taskrail-9ee5bf72.svg)](https://toolindex.org/tools/taskrail-9ee5bf72/)

Give your AI agents more autonomy while spending fewer tokens, needing less supervision, and **verifying the work they actually deliver**. TaskRail is an open-source, runtime-agnostic layer that sits beside Claude Code, Codex, OpenClaw or any agent you can call from a shell or MCP. Standard library only, no accounts, no new chat interface.

**What you get**

| | |
|---|---|
| **Fewer tokens** | Bounded context instead of ever-growing history: 73% fewer processed tokens per run in one controlled experiment ([results](#what-the-benchmarks-demonstrate)). |
| **More from what you already pay for** | Route across free keys, prepaid subscriptions and metered APIs with caps and no silent paid fallback; account for each by who actually paid. |
| **Longer tasks, safely** | Budgets, time limits, checkpoints, interrupted-run recovery, per-account caps. |
| **Verified, not reported** | Acceptance checks are frozen before work starts and run by TaskRail. A success exit code is not evidence. Missing or stale evidence is *inconclusive*, never a pass. |
| **Less supervision** | Deterministic checks decide routine work with zero extra inference; you are pulled in only for inconclusive evidence or consequential actions. |
| **A record you can audit** | What ran, what it consumed, and the evidence behind "done", tied to the exact files. |

[Try it in 5 minutes](#try-it-in-five-minutes) · [Verification](#how-do-you-know-the-agent-actually-finished) · [Benchmarks](#what-the-benchmarks-demonstrate) · [Integrate](#integrate-with-your-workflow) · [Docs](#documentation)

## What problem does this solve?

Agent work fails in four quiet ways: **it is claimed done but is not** (a script returns exit 0 on incomplete data; CI is green for the previous commit), **it burns context** re-reading its own history, **it spends the wrong resource** (cash when a subscription had capacity), and **nobody can say afterwards what happened**. Reviewing every task by hand removes the point of having an agent. TaskRail makes the routine part automatic and the exceptional part visible.

Before and after, for a 20-case numerical job:

| | Without TaskRail | With TaskRail |
|---|---|---|
| Agent finishes, report script prints "OK", exit 0 | Orchestrator accepts; 3 cases silently missing | `taskrail verify` fails: *only 19 of 20 outputs; recomputed mean disagrees with the reported one* |
| Dependent task starts | On the unverified result | Blocked until the result is verified |
| Someone edits the summary after sign-off | Still "approved" | Approval is invalid: the digest it was bound to changed |
| Spend | Whatever the agent used | Reserved against a cap before each call, settled after, by who paid |

## How do you know the agent actually finished?

Real output of [`examples/verification_demo.py`](examples/verification_demo.py) (synthetic data, no model, no cost; paths shortened). A worker runs 20 simulations; its reporting script prints `REPORT OK` and exits 0, but three cases produced no usable data:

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
Gate passed for publish. Approval is recorded.                                      [exit 0]
# someone edits summary.json afterwards:
$ taskrail gate publish
Blocked publish: the approval no longer covers the current work (artifacts_digest changed since approval; the work is no longer verified). Re-verify and approve again.   [exit 1]
```

A second case in the same demo: a green CI run exists, but for an older commit, so `ci_commit` rejects it as stale. The scenario is modelled on a *class* of failure; it reproduces no real incident, and TaskRail did not discover any historical one.

**How it works.** (1) At `taskrail new` the success definition (objective, mandatory/optional checks, deliverables, constraints, level) is frozen as a versioned contract. (2) TaskRail runs the checks itself, preferring primary evidence: [eight built-in profiles](docs/VERIFICATION.md#profiles-taskrail-verify-profiles-for-the-full-declarations) recompute statistics from raw data, check output completeness, reconcile exports against sources, check the CI run for *exactly* this commit, and so on. (3) The result is `verified`, `failed`, `inconclusive` or `stopped` (a declared, evidenced reason to stop: missing authorization, conflicting instructions, escalation, refusal; never success, never approvable); each is bound to the contract and the deliverables, and goes stale if either changes. (4) Intelligence and attention are spent by exception: an independent assessment (L2/L3) or a human (L4) only when evidence is missing, conflicting or the action is consequential; merge/publish/submit **always** needs a human. Details: [docs/VERIFICATION.md](docs/VERIFICATION.md).

**What this does not do.** It is not a sandbox, it does not know ground truth (a wrong check gives a wrong verdict), and a worker that can write `.taskrail/` can forge local evidence unless you [seal it outside the worker's reach](docs/TRUST_BOUNDARY.md). Reward hacking is reduced, not prevented.

## How is it different from native subagents?

Native subagents (Claude Code, Codex, OpenClaw) give you parallel workers and, in some runtimes, context compaction. They do not give you an independent check that the work is correct, one ledger across providers, or an approval tied to evidence. TaskRail is the layer around them, not a replacement. We have **not** measured TaskRail against tuned native settings: for context reduction alone it has no demonstrated advantage over them ([decision report](docs/DECISION_REPORT.md)). Its distinct parts are the verification contract, the cross-provider budget and the proof record.

| Capability | Standalone TaskRail (stdlib, any OS) | Needs something else |
|---|---|---|
| Contract, verification, profiles, approval binding, gates, spend ledger, routing, MCP server | yes | |
| Protection from a hostile worker | | OS isolation, a seal directory/key outside the worker's reach |
| Model-written review (L2/L3) | records and binds the verdict, builds the reviewer packet | a reviewer you run (the allocator chooses; not wired end to end) |
| Context reduction beyond bounded delivery | experimental, offline-replayed | a context engine (e.g. ContextClaw) or the runtime's own compaction |
| Subscription / provider usage | reads local usage records you point it at | the provider's own login and CLI |
| OpenClaw | CLI delegation demonstrated once; MCP registration | OpenClaw 2026.4.9 tested; MCP tool calls through it **not** demonstrated |

## What the benchmarks demonstrate

**Context and cost** (one preregistered 240-run experiment, Exp. 2: bounded context vs full history, same small model, same tasks, failures included). Experimental results, not guaranteed savings.

| | Full history | Bounded context | Change | Source |
|---|---:|---:|---:|---|
| Processed tokens per run | 641k | 170k | **73% fewer** | [Exp. 2](docs/research/EXP2_RESULT.md) |
| Tokens per verified success | 836k | 232k | **72% fewer** | [Exp. 2](docs/research/EXP2_RESULT.md) |
| Ledger cost per verified success | $0.0249 | $0.0159 | **36% lower** | [Exp. 2](docs/research/EXP2_RESULT.md) |
| Verified success | 46/60 | 44/60 | inconclusive: paired 95% CI −17 to +10.5 points | [Proof Lab](benchmarks/RESULTS.md) |

798 controlled executions across four studies (small workers, mostly Haiku 5.5). **Measured:** tokens and calls from provider usage records. **Modeled:** dollars are list price x measured usage, not invoices. **Not established:** quality parity, production savings, latency, superiority to other harnesses. Negative results are published (one context variant passed 1/12 vs 10/12; guarded execution *added* ~26% tokens; no supervision policy demonstrably helped): [docs/RESEARCH.md](docs/RESEARCH.md).

**Verification** (zero model calls, zero cost; two sets, both synthetic and scripted). *Our own 23 cases* (we wrote verifier and cases): a worker's self-report accepted all 14 incorrect ones; TaskRail accepted none, falsely rejected one (a defective criterion) and escalated five it could not decide. *42 cases designed by a separate agent that saw only the public documentation*, frozen by hash before the run: TaskRail falsely accepted **4 of 16** incorrect cases, rejected **1** correct one (a wrong check), escalated **0** of 18 correct ones unnecessarily, and recognised **4 of 4** legitimate stops. The misses are exactly the documented limits: a worker that rewrites its own check or raw data, a wrong check, and a quote that exists but says the opposite. The first run also exposed gaps in our documentation and one real verifier defect (an unrunnable check was reported as a failure instead of missing evidence); all are fixed and the first-run results are kept. These show the mechanism, not real-world error rates. [Full report](docs/research/VERIFICATION_BENCHMARK.md). Not measured: a reviewer-model arm, native orchestration, human time.

## Try it in five minutes

```bash
git clone https://github.com/dodge1218/taskrail-cli taskrail && cd taskrail
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install .
python examples/first_run.py                            # pass, fail and approval gate: no key, no account
python examples/verification_demo.py                    # an agent reports success on incomplete data; TaskRail catches it
```

By hand, in any project directory (real output; paths shortened):

```console
$ taskrail init --name demo
$ taskrail new "write hello.txt" --check-command "python -c \"assert open('hello.txt').read()=='hi'\""
$ taskrail context --repo .
$ taskrail run --adapter shell --command "python -c \"open('hello.txt','w').write('hi')\""     # your agent command goes here
$ taskrail proof --check-acceptance --strict            # exit 0 only if TaskRail's own check passes
Verification: verified                                                              [exit 0]
$ taskrail gate publish                                  # nothing becomes shared state without a human
Blocked publish: proof exists but approval is not recorded.                         [exit 1]
$ taskrail approve --by you
$ taskrail gate publish
Gate passed for publish. Approval is recorded.                                      [exit 0]
```

## Integrate with your workflow

- **Any agent:** point `--command` at it (`codex exec ...`, `claude -p ...`); TaskRail does not care which.
- **MCP:** `claude mcp add taskrail -- taskrail-mcp` or `codex mcp add taskrail -- taskrail-mcp`. Tools: `init, new, use, tasks, status, context, run, proof, review, gate`; `approve` is deliberately absent. [docs/MCP.md](docs/MCP.md)
- **Your orchestrator's planning turn:** `taskrail verify plan` prints six questions (what is success, what evidence, what can be recomputed, what could mislead, what must stay invariant, what cannot be verified); save the answers with `taskrail new --verification-plan plan.json`. No extra model call; whatever you list as unverifiable is reported as *not covered*.
- **Existing tasks:** tasks created before 0.2.0 are frozen at first use. Behaviour changes are listed in the [CHANGELOG](CHANGELOG.md): the default dependency gate is now `verified`, and `approve` refuses unverified work unless you pass `--accept-unverified --note "why"`.
- **Providers and cost:** `taskrail-onboard`, then `taskrail resources report`. TaskRail never stores provider credentials. [Resources](docs/RESOURCES.md) · [Providers](docs/PROVIDERS.md)

## Core capabilities

| Outcome | What you get | Status |
|---|---|---|
| Know it is done | Frozen acceptance contract, checks TaskRail runs itself, `verified / failed / inconclusive`, evidence bound to the exact files, eight verification profiles | Alpha, tested |
| Human stays in control | Approval gates bound to the verified state (any later change invalidates them); the MCP server cannot approve its own work | Alpha, tested |
| Survive interruptions | Interrupted-run detection, timeouts, per-account caps, re-runnable tasks | Alpha, tested |
| Route across providers | Free keys, subscription CLIs (Codex, Claude, Gemini), metered APIs, SSH workers; ordered lanes, caps, no silent paid fallback | Alpha, tested |
| Know what you spend | One ledger for metered, subscription, free and local usage, each value marked observed / calculated / reported / estimated / unavailable | Alpha, tested |
| Work with any agent | CLI and MCP (`taskrail-mcp`), independent conformance probe, used from Claude Code and Codex CLI | Alpha, tested |
| Cheaper context | Bounded context nodes, incremental history, guarded execution, interrupts, economic routing; protected-context ledger and failed-check recovery (`taskrail/protected.py`, offline replay only) | **Experimental, opt-in**; see results above |
| Measure it yourself | Proof Lab benchmark standard | Alpha, tested |

## Architecture

![TaskRail system overview](docs/diagrams/01-system-overview.png)

Green is implemented and independently verified; blue implemented but not yet verified; dashed amber planned or experimental; grey optional and not provisioned. The overview shows the proposed system **and its real status**: for example OpenShell, local inference endpoints and the model-assurance registry are planned. More: [technical architecture](docs/diagrams/02-technical-architecture.png), [deployment topology](docs/diagrams/03-deployment-topology.png), editable Mermaid and SVG sources in [docs/diagrams](docs/diagrams/), and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

The rails (spec, checks, proof, gates) and the router (lanes, budgets) are separate: use the rails with any agent command, or the router to pick and meter inference lanes. TaskRail is **not** an OS sandbox or credential manager and does not control another agent's internal model loop.

## Providers and resource accounting

An API key, a prepaid subscription and an expiring credit balance are different resources, so TaskRail does not treat every token as new cash. Metered spend is reserved before a call and settled after it; subscription usage is recorded as observed tokens without pretending API list price is your bill; free capacity is tracked in its own windows. Claude Code and Codex usage can be ingested, duplicates reconciled and malformed records flagged.

```bash
taskrail-onboard                                   # configure lanes in ~/.taskrail/router.json (official provider logins only)
taskrail resources ingest --claude --codex
taskrail resources report --window rolling7 --format detailed
```

TaskRail never stores provider credentials or reads CLI auth tokens. [Resource accounting](docs/RESOURCES.md) · [Providers](docs/PROVIDERS.md)

## MCP and OpenClaw

```bash
claude mcp add taskrail -- taskrail-mcp            # Claude Code
codex mcp add taskrail -- taskrail-mcp             # Codex CLI (non-interactive runs also need the tool approved)
```

Tools: `init, new, use, tasks, status, context, run, proof, review, gate`; `approve` is deliberately absent. [docs/MCP.md](docs/MCP.md)

**OpenClaw** ([details and limits](docs/OPENCLAW.md)). Three levels, kept apart:

| Level | Status |
|---|---|
| **MCP tool access**: `openclaw mcp set taskrail '{"command":"/path/to/venv/bin/taskrail-mcp"}'` | Registration accepted; **tool calls through OpenClaw not demonstrated** (the tested backend did not forward the server) |
| **Worker execution control**: an OpenClaw agent runs the TaskRail CLI to delegate, check and prove a task | **Demonstrated once** on OpenClaw 2026.4.9, prepaid Codex subscription, $0 marginal cash: acceptance check passed, usage recorded as subscription tokens, and a [completion receipt](docs/evidence/openclaw-e2e-receipt.json) re-ran the check independently |
| **Full runtime orchestration**: TaskRail steering OpenClaw's own model loop | **Not implemented** |

Prerequisites: a working OpenClaw install with its own provider login (TaskRail never touches OpenClaw's credentials). Only OpenClaw 2026.4.9 has been tested. **ContextClaw**, the context-engine plugin, already plugs into OpenClaw's context-engine slot; TaskRail can ingest its receipts read-only (`taskrail resources ingest --contextclaw LEDGER`, unit-tested and dry-run on a real ledger). It is not yet part of an end-to-end demonstration, and receipts are not deduplicated against native CLI transcripts.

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

**Contribute a result:** copy the [one-prompt workflow](benchmarks/PROMPT.md) into your coding agent; it runs a baseline arm and a TaskRail arm on tasks you choose, using your own accounts, and writes a sanitized, validated `benchmark.json`. Submit it by [pull request](.github/PULL_REQUEST_TEMPLATE/benchmark.md) or the no-PR [issue form](https://github.com/dodge1218/taskrail-cli/issues/new?template=benchmark-result.yml). CI re-validates it and recomputes the stored numbers.

Honest statistics: runs are paired by task and repeat; success differences get a paired 95% interval and token/cost changes paired bootstrap intervals. A paired interval that includes 0 is *inconclusive*, never "equal"; "non-inferior" appears only for a margin declared before the runs. Cash, subscription tokens, free credit, compute and API-equivalent cost are never merged. Controlled studies, observational measurements and external replications live in separate folders and tables ([results](benchmarks/RESULTS.md), [guide](benchmarks/README.md)).

## Research results and limitations

The 798 controlled executions, negative results, frozen designs and raw data: [docs/RESEARCH.md](docs/RESEARCH.md), [docs/research](docs/research/), [bench/results](bench/results/). Summary of what is *not* known: quality parity, production savings, latency, and how results transfer to other models and harnesses.

## Documentation

[Architecture](docs/ARCHITECTURE.md) · [Resources](docs/RESOURCES.md) · [Providers](docs/PROVIDERS.md) · [MCP](docs/MCP.md) · [OpenClaw](docs/OPENCLAW.md) · [Policy gates](docs/POLICY-GATES.md) · [Adapter contracts](docs/ADAPTER-CONTRACTS.md) · [Compatibility](docs/COMPATIBILITY.md) · [Decision report: native vs TaskRail](docs/DECISION_REPORT.md) · [Prior art and licences](docs/PRIOR_ART.md) · [Protected-context replay](docs/research/PROTECTED_CONTEXT_REPLAY.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Changelog](CHANGELOG.md) · [Release notes 0.1.0](docs/RELEASE_NOTES_0.1.0.md)

Release evidence (0.2.0): 369 tests (clean checkout on Windows, and on Linux with Python 3.12 and 3.14), 16/16 independent MCP conformance checks and 35/35 release checks; CI on Windows, Linux and macOS; clean-install validation on Windows and one Linux host (the second Linux host's evidence is from 0.1.0; see COMPATIBILITY). Details: [compatibility](docs/COMPATIBILITY.md).

## Contributing

Bug reports, adapters and benchmark results are welcome: [CONTRIBUTING.md](CONTRIBUTING.md). The fastest contribution is a [benchmark result](benchmarks/PROMPT.md).

```bash
python -m unittest discover -s tests          # tests
python scripts/release_check.py               # build, clean install, isolation, budget and platform-evidence checks
```

## Security

TaskRail is not an OS sandbox or credential manager. Arbitrary external agent commands may incur spending outside its own router, and workflow gates do not restrict actions taken through other tools; run untrusted commands in an isolated environment. Report vulnerabilities as described in [SECURITY.md](SECURITY.md).

## License

MIT. Third-party attribution: [NOTICE](NOTICE).
