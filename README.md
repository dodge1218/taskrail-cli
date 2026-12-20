# TaskRail

**Run agents. Control inference spending. Verify results.**

[![release](https://img.shields.io/github/v/release/dodge1218/taskrail-cli)](https://github.com/dodge1218/taskrail-cli/releases)
[![tests](https://github.com/dodge1218/taskrail-cli/actions/workflows/test.yml/badge.svg)](https://github.com/dodge1218/taskrail-cli/actions/workflows/test.yml)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![maturity](https://img.shields.io/badge/maturity-alpha-orange)

TaskRail is an open-source, runtime-agnostic toolkit for **executing, verifying and budgeting agent work**. It works alongside the agents and subscriptions you already use, through a CLI or MCP tools. No new chat interface, daemon, hosted service or model; the core is Python standard library only.

Every task gets a spec, a budget and an **acceptance check that TaskRail runs itself**, so "done" means the check passed, not that the worker said so. Spending is tracked by who paid: cash, prepaid subscription or free credit. If you run substantial AI workloads, the number that matters is **cost and tokens per *verified* success**; TaskRail measures exactly that.

[Quickstart](#quickstart) · [Measured results](#measured-results) · [Proof Lab](#proof-lab-benchmark-your-own-workload) · [OpenClaw](#mcp-and-openclaw) · [Docs](#documentation)

## Measured results

From one preregistered 240-run experiment (Exp. 2: bounded context vs full history, same model, same tasks, failures included). These are experimental results, not guaranteed savings.

| | Full history | Bounded context | Change | Source |
|---|---:|---:|---:|---|
| Processed tokens per run | 641k | 170k | **73% fewer** | [Exp. 2](docs/research/EXP2_RESULT.md) |
| Tokens per verified success | 836k | 232k | **72% fewer** | [Exp. 2](docs/research/EXP2_RESULT.md) |
| Ledger cost per verified success | $0.0249 | $0.0159 | **36% lower** | [Exp. 2](docs/research/EXP2_RESULT.md) |
| Verified success | 46/60 | 44/60 | inconclusive: paired 95% CI for the difference is −17 to +10.5 points | [Proof Lab](benchmarks/RESULTS.md) |

**798 primary controlled executions** across four preregistered studies (pilot 240, Exp. 2 240, Exp. 3 48, Exp. 4 270); every worker is a small model (Haiku 5.5; one Exp. 4 arm also used a Sonnet 5.5 reviewer), with failures counted.

- **Measured:** tokens and calls from provider usage records. **Modeled:** dollars are list price x measured usage from the router ledger, not invoices; some large-history estimates include a modeled long-prompt price tier. **Cash** was not measured per arm.
- **Not established:** general quality parity, production savings, latency, or superiority to other harnesses. We have not measured production workloads.
- **Negative results are published:** one context variant passed 1/12 runs against 10/12, a guarded-execution pilot *added* ~26% tokens, and no supervision policy demonstrably helped. See [research results and limitations](docs/RESEARCH.md).

## Quickstart

```bash
git clone https://github.com/dodge1218/taskrail-cli taskrail && cd taskrail
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install .
python examples/first_run.py                            # no API key, no account: pass, fail and approval gate
```

The same flow by hand, in any project directory (real output; paths shortened):

```console
$ taskrail init --name demo
Initialized TaskRail state at <project>/.taskrail
$ taskrail new "write hello.txt" --check-command "python -c \"assert open('hello.txt').read()=='hi'\""
Wrote <project>/.taskrail/tasks/task-1797738526801149200.json
Active task: task-1797738526801149200
$ taskrail context --repo .
Wrote <project>/.taskrail/task-artifacts/task-1797738526801149200/context.json with 0 included files
$ taskrail run --adapter shell --command "python -c \"open('hello.txt','w').write('hi')\""      # your agent command goes here
Worker run run-1797738527444718500 finished as idle. Artifacts: <project>/.taskrail/task-artifacts/...
$ taskrail proof --check-acceptance --strict            # exit 0 only if TaskRail's own check passes
Wrote <project>/.taskrail/task-artifacts/task-1797738526801149200/proof.json      [exit 0]
$ taskrail gate publish                                  # nothing becomes shared state without a human
Blocked publish: proof exists but approval is not recorded.                          [exit 1]
$ taskrail approve --by you
Approved task task-1797738526801149200.
$ taskrail gate publish
Gate passed for publish. Approval is recorded.                                       [exit 0]
```

Point `--command` at a real agent (`codex exec ...`, `claude -p ...`); TaskRail does not care which. Resource accounting, on synthetic sample data (`python examples/resource_accounting/make_sample.py`):

```text
TASKRAIL RESOURCE STATUS
Resources, rolling7 window 2026-12-12 to 2026-12-19 (calculated):
  api_key (metered): $0.04  tokens 42,500
  codex_plan: fee not configured
    Weekly allowance:        unavailable (no provider telemetry)
    Weekly tokens:           71,300  [observed]  API-equivalent unavailable (reference)
  Actual marginal cash:      $0.04
  API-equivalent value:      $0.04*  [reference, never the objective]
```

## Core capabilities

| Outcome | What you get | Status |
|---|---|---|
| Know it is done | Task specs, independent acceptance checks, proof packets with hashes and evidence labels | Alpha, tested |
| Human stays in control | Approval gates; the MCP server cannot approve its own work | Alpha, tested |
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

Release evidence: 308 tests, 16/16 independent MCP conformance checks and 35/35 release checks; CI on Windows, Linux and macOS; clean-install validation on Windows and two Linux hosts. Details: [compatibility](docs/COMPATIBILITY.md).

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
