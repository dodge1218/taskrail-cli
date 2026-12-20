# TaskRail

**Run more useful AI-agent work with the resources you already have.**

[![tests](https://github.com/dodge1218/taskrail-cli/actions/workflows/test.yml/badge.svg)](https://github.com/dodge1218/taskrail-cli/actions/workflows/test.yml)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![status](https://img.shields.io/badge/status-alpha-orange)

TaskRail is an open-source, runtime-agnostic toolkit for **agent execution, inference economics, and verifiable results**. It gives your agents a common way to delegate work, choose between inference providers, enforce budgets, recover from interruptions, and verify completion against explicit acceptance criteria.

Keep the agents and subscriptions you already use. TaskRail sits alongside them through a CLI or MCP tools; it does not require a new chat interface, daemon, or model.

**Early benchmark results:** 73% fewer processed tokens per run and 36% lower ledger cost per verified success in a 240-run bounded-context experiment. A separate corrected-task follow-up (8 runs per arm, incremental-context arm vs long context) achieved 74% fewer tokens and about 70% lower ledger cost with 7/8 successes in both arms. These are experimental results, not guaranteed savings or proof of general quality parity.

**If you process billions of tokens:** the unit that matters is cost and tokens per *verified* success, split by who paid (cash, prepaid subscription, free credit). In our controlled runs most of the tokens were re-read context (Exp. 2 baseline: 641k processed tokens per run, 85k-token median request), which is what bounded context removes. We have **not** measured production workloads yet and do not extrapolate these percentages to yours; a measurement path for your own workload is [Proof Lab](benchmarks/README.md) (alpha).

[Get started](#quickstart-about-two-minutes-no-account-needed) · [Measured results](#measured-efficiency) · [Resource accounting](#know-what-your-agents-actually-cost) · [Architecture](docs/ARCHITECTURE.md)

## What you get

| Problem | What TaskRail gives you |
|---|---|
| **Paying for inference you could run on prepaid capacity** | Configurable provider lanes for free keys, existing subscription CLI sessions, credits and metered APIs. Apply per-lane limits and route new work according to your policy. Optional economic routing prioritizes eligible prepaid/free capacity and prevents silent paid fallback. |
| **No reliable picture of where your tokens and money go** | Reconciled usage records, cash spending, API-equivalent reference value, account windows and allowance telemetry where available. Distinguish what was actually charged from what your subscription usage would have cost at API list prices. |
| **Agents consuming enormous context on every decision** | Experimental bounded-context nodes, selective retrieval, incremental history and guarded execution to test cheaper requests without changing model weights. |
| **A model claiming success without evidence** | Task specifications, independent acceptance commands and proof packets. Completion depends on the check, not the worker's assertion. |
| **Long jobs interrupted by a crash or rate limit** | Persistent task state, interrupted-run detection, timeouts, recovery and per-account caps. |
| **Expensive or irreversible actions taken without review** | Explicit workflow gates and human approval; an MCP worker cannot approve its own work through TaskRail. |
| **Different agents and machines, different interfaces** | A common CLI/MCP interface, shell adapters, provider-specific lanes and remote CLI workers over SSH. |

TaskRail is for developers running sustained agent workloads, teams coordinating multiple AI providers, and researchers who want reproducible cost-versus-quality measurements.

## How it works

```mermaid
flowchart LR
  U[Developer or agent] -->|CLI or MCP| R[Task specification and limits]
  R --> RT[Optional provider router]
  R --> W[Worker command]
  RT --> F[Free key]
  RT --> S[Subscription CLI]
  RT --> A[Metered API]
  F --> L[(Usage ledger)]
  S --> L
  A --> L
  W --> P[Independent acceptance checks]
  P --> E[Proof packet]
  E --> G{Human approval gate}
  L --> M[Cost, tokens and allowance report]
```

The rails and router are separate: use the execution and verification layer with an existing agent command, or use the router to select and meter inference lanes. TaskRail's own workers can be controlled at runtime; calling TaskRail from another agent does not automatically give it control over that agent's internal model loop.

The core is Python standard library only. No model training, mandatory provider, hosted service, or telemetry. See [architecture](docs/ARCHITECTURE.md) and [adapter contracts](docs/ADAPTER-CONTRACTS.md).

## Measured efficiency

The context studies compare **complete executions**, including failed runs, against matching long-context baselines with task acceptance checks. The four preregistered main runs (guarded-execution pilot 240, Exp. 2 240, Exp. 3 main 48, Exp. 4 supervision 270) contain 798 executions, normalized from raw rows in [bench/results](bench/results/); the follow-ups below add 42 more. Every worker is Claude Haiku 5.5 (Exp. 4 also used a Sonnet 5.5 reviewer in one arm), on controlled synthetic coding workloads with one author-written task set.

| Study / comparison | Fewer tokens per run | Lower ledger cost per run | Verified success (baseline → TaskRail) |
|---|---:|---:|---:|
| [Exp. 2: bounded context](docs/research/EXP2_RESULT.md) | **73%** | **39%** | 46/60 → 44/60 |
| [Exp. 3: fresh bounded nodes](docs/research/EXP3_RESULT.md) | **86%** | **94%*** | 10/12 → 8/12 |
| [Exp. 3: incremental context](docs/research/EXP3_RESULT.md) | **81%** | **96%*** | 10/12 → 1/12 |
| [Exp. 3: corrected due-dates task, separate follow-up](docs/research/EXP3_RESULT.md#corrected-due_dates-separate-set-exp2-project-8-runs-per-arm) | **74%** | **70%** | 7/8 → 7/8 |

\* The large-history cost estimates include a modeled 5× long-prompt price tier on the baseline; this is not verified invoice savings. Percentages are rounded. Other dollar figures are ledger-based, not independently reconciled provider invoices.

### Why reducing context matters

In Experiment 2 (240 runs across four arms), the bounded-context arm vs the full-history arm achieved:

| Metric | Long context | Bounded context | Difference |
|---|---:|---:|---:|
| Median input tokens per model call | 85,164 | 6,476 | **13.2× smaller** |
| Processed tokens per run | 641,000 | 170,000 | **73% fewer** |
| Tokens per verified successful task | 836,000 | 232,000 | **72% fewer** |
| Ledger cost per verified successful task | $0.0249 | $0.0159 | **36% lower** |
| Model calls per run | 7.5 | 23.1 | 3.1× more |
| Verified success | 46/60 | 44/60 | Quality parity not established |

Processed tokens include cache reads and writes, not just newly billed input. Saving a token is not necessarily saving a dollar: context caching, call counts, model pricing, and completion rates all matter.

### What did not work

- [Guarded execution pilot (240 runs)](docs/research/PILOT_RESULT.md): no reduction in total model calls on short tasks; guarded execution added about 26% tokens and 13% cost per verified success.
- [Incremental context (Exp. 3)](docs/research/EXP3_RESULT.md): the main arm missed a historical changelog requirement and passed only 1/12 runs. The cheaper configuration did not preserve quality.
- [Supervision experiment (270 runs)](docs/research/EXP4_RESULT.md): no policy demonstrably improved verified success; aggressive independent review increased reported cost per success. [Follow-up](docs/research/EXP4_FOLLOWUP.md) documents detector and benchmark-design defects.

These findings motivate selective context and supervision research rather than making either a default. They do **not** establish universal savings, quality non-inferiority, latency improvements, or superiority to other harnesses. TaskRail's guarded execution design acknowledges [HarnessMinusMinus](https://github.com/microsoft/HarnessMinusMinus) in [NOTICE](NOTICE); there is no matched head-to-head benchmark.

Measured ledger spend for these runs (router ledger, list price x provider usage; not reconciled against invoices) was about $4.0 (Exp. 2), $5.35 (Exp. 3), $2.9 (Exp. 4) and $0.11 (pilot). The frozen designs, reports, raw run data and analysis scripts are included in [docs/research](docs/research/) and [bench](bench/). Supervising development-session overhead is not included in the per-arm efficiency numbers. No additional experiment is required to use the core rails or resource ledger.

## Quickstart (about two minutes, no account needed)

```bash
git clone https://github.com/dodge1218/taskrail-cli taskrail && cd taskrail
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install .
python examples/first_run.py                              # reproducible demo: pass, fail, approval gate
```

By hand, in any project directory:

```bash
taskrail init --name demo
taskrail new "write hello.txt" --check-command "python -c \"assert open('hello.txt').read()=='hi'\""
taskrail context --repo .
taskrail run --adapter shell --command "python -c \"open('hello.txt','w').write('hi')\""   # your agent command goes here
taskrail proof --check-acceptance --strict        # exit 0 only if the check passes, whatever the worker said
taskrail gate publish                             # blocked until a human records approval
taskrail approve --by you
```

Point `--command` at a real agent (`codex exec ...`, `claude -p ...`, `taskrail-router ...`). TaskRail does not care which.

## Benchmark your own workload (Proof Lab, alpha)

Does TaskRail save tokens or money on *your* work without hurting quality? Measure it, and share the result if you like:

```bash
pip install .                                   # from a clone; no PyPI release yet
taskrail-bench validate                         # check the committed results
```

1. **One prompt.** Copy [`benchmarks/PROMPT.md`](benchmarks/PROMPT.md) into your coding agent. It runs a baseline arm and a TaskRail arm on tasks you choose, with your own accounts, and writes a sanitized, validated `benchmark.json`.
2. **Submit through GitHub.** Fork, add the file under `benchmarks/submissions/<controlled|observational|replications>/<your-id>/`, run `taskrail-bench summarize --write` and `taskrail-bench tables`, and open a pull request with the [benchmark template](.github/PULL_REQUEST_TEMPLATE/benchmark.md). CI re-validates it and checks that the stored numbers match a recomputation.
3. **Honest statistics.** Runs are paired by task and repeat; the success difference gets a paired (Newcombe) 95% interval and token and cost changes get paired bootstrap intervals. A paired interval that includes 0 is reported as *inconclusive*, never as "equal"; overlapping intervals are not evidence of equivalence, and "non-inferior" appears only for a margin declared before the runs. Cash, subscription tokens, free credit, compute and API-equivalent cost are never merged. Results so far: [benchmarks/RESULTS.md](benchmarks/RESULTS.md) (the 798 preregistered executions plus a clearly labelled zero-cost demo).

## Know what your agents actually cost

An API key, an already-paid subscription and an expiring credit balance are different resources. TaskRail keeps them separate rather than treating every token as a new cash expense.

- **Metered API:** track settled cost, reserve budget before calls, and stop at configured limits.
- **Subscription:** track observed tokens, requests, plan and available allowance data without pretending that API list price is your bill.
- **Free and promotional capacity:** track configured windows and credits separately from cash charges.
- **Multiple sessions:** ingest Claude Code and Codex usage, router ledgers and task receipts; reconcile duplicate records and flag malformed or missing data.
- **Resource priority:** opt in to policy-aware routing that can use free capacity and eligible subscriptions before paid inference.

```text
$ python examples/resource_accounting/make_sample.py        # synthetic data
TASKRAIL RESOURCE STATUS
Resources, rolling7 window 2026-12-12 to 2026-12-19 (calculated):
  api_key (metered): $0.04  tokens 42,500
  codex_plan: fee not configured
    Weekly allowance:        unavailable (no provider telemetry)
    Weekly tokens:           71,300  [observed]  API-equivalent unavailable (reference)
  Actual marginal cash:      $0.04
  API-equivalent value:      $0.04*  [reference, never the objective]
  Data quality:              partial
```

Get a compact, detailed or machine-readable report:

```bash
taskrail resources ingest --claude --codex
taskrail resources report --window rolling7 --format detailed
taskrail resources report --window provider --format json
taskrail resources explain
```

Every reported value is marked observed, calculated, reported, estimated, or unavailable. Codex exposes allowance data through session telemetry; Claude Code's exact allowance is not exposed in its local logs. TaskRail never infers subscription usage percentages from token counts.

[Resource accounting and routing policy](docs/RESOURCES.md) · [Provider setup](docs/PROVIDERS.md)

## Configure providers

Run `taskrail-onboard` to configure lanes in `~/.taskrail/router.json`. Supported configurations include OpenAI and Anthropic API keys, compatible Anthropic endpoints, logged-in Codex and Gemini CLI workers, and CLI workers over SSH.

Use your provider's official login flow. TaskRail does not store the provider's credentials or read CLI authentication tokens. The Codex subscription adapter checks the login mechanism and can require a successful validation before routing work.

A policy can try an eligible free lane first, then a subscription, then a metered API (if allowed). The router skips capped, disabled, exhausted or cooling-down lanes and records the reason. See [provider configuration examples](docs/PROVIDERS.md).

## Use it from an agent (MCP)

```bash
claude mcp add taskrail -- taskrail-mcp          # Claude Code
codex mcp add taskrail -- taskrail-mcp           # Codex CLI (non-interactive runs also need the tool approved)
```

Any MCP client can launch `taskrail-mcp` over stdio; the current directory is the project. Tools: `init, new, use, tasks, status, context, run, proof, review, gate`.
`approve` is **not** exposed, so an agent cannot approve its own work. See [docs/MCP.md](docs/MCP.md).

### OpenClaw

TaskRail needs no plugin to be reachable from [OpenClaw](docs/OPENCLAW.md); OpenClaw's own MCP registry takes it, and a read-only adapter can ingest [ContextClaw](docs/OPENCLAW.md) receipts into the resource ledger:

```bash
openclaw mcp set taskrail '{"command":"/path/to/venv/bin/taskrail-mcp"}'
taskrail resources ingest --contextclaw ~/.openclaw/contextclaw/ledger-v2.jsonl
```

Demonstrated once, at $0 marginal cash on a prepaid subscription: an OpenClaw agent delegated a harmless task to TaskRail through its shell, TaskRail's acceptance check passed, the Codex transcript tokens were recorded as subscription usage, and a [completion receipt](docs/evidence/openclaw-e2e-receipt.json) re-ran the check independently and said "verified". **Not demonstrated:** OpenClaw calling the TaskRail *MCP tools* (the tested OpenClaw version did not forward the server to its CLI backend). Details and limits: [docs/OPENCLAW.md](docs/OPENCLAW.md).

## What is ready today?

| Capability | v0.1.0 status |
|---|---|
| Task specifications, independent acceptance checks, proof packets, approval gates | Alpha; implemented and tested |
| Router, API/subscription/free/remote lanes, caps and recovery | Alpha; implemented and tested |
| Resource accounting, usage reconciliation and reports | Alpha; implemented and tested |
| CLI and MCP | Alpha; independent MCP conformance, real invocation from Claude Code and Codex CLI |
| Bounded context, incremental nodes, guarded execution, interrupts, economic routing | Experimental; opt-in |
| Proof Lab benchmark standard (`taskrail-bench`) | Alpha; schema, paired statistics, CI-checked submissions |
| OpenClaw integration | Alpha; MCP registration and one end-to-end CLI delegation demonstrated; MCP tool calls through OpenClaw not yet |

**Release evidence:** 297 tests, 16/16 independent MCP conformance checks and 35/35 release checks. Clean-install validation on Windows and two Linux hosts; macOS covered by CI. See [compatibility](docs/COMPATIBILITY.md) for exact scope and [release notes](docs/RELEASE_NOTES_0.1.0.md).

TaskRail is not an OS sandbox or credential manager. Arbitrary external agent commands may incur spending outside its own router, and workflow gates do not restrict actions taken through other tools. Run untrusted commands in an appropriately isolated environment.

## More

[Troubleshooting](docs/TROUBLESHOOTING.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Release notes 0.1.0](docs/RELEASE_NOTES_0.1.0.md) ·
[Policy gates](docs/POLICY-GATES.md) · [Adapter contracts](docs/ADAPTER-CONTRACTS.md)

```bash
python -m unittest discover -s tests          # tests
python scripts/release_check.py               # build, clean install, isolation, budget and platform-evidence checks
python scripts/mcp_conformance.py             # independent MCP client probe
```

MIT licensed. Third-party attribution: [NOTICE](NOTICE).

