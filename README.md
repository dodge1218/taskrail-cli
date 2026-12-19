# TaskRail

[![tests](https://github.com/dodge1218/taskrail-cli/actions/workflows/test.yml/badge.svg)](https://github.com/dodge1218/taskrail-cli/actions/workflows/test.yml)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![status](https://img.shields.io/badge/status-alpha-orange)

**Bounded agent work with spend control and honest accounting.** TaskRail wraps a job for any coding agent in a spec, a token and time
budget, stop conditions, and acceptance checks that *code* runs, not the model. A router sends each job to the cheapest lane that has headroom
(a free key, a subscription CLI, a pay-per-token API) and writes every call to a ledger. A resource report shows what you actually spent versus
what the same tokens would cost at list price, and says which numbers were observed and which were estimated.

Python standard library only. No daemon and no telemetry; the only network traffic is to the model providers you configure. Works from a terminal or as an MCP server for any MCP client.

## Why

- Agents say "done" when they are not. TaskRail runs your acceptance command and ignores the claim.
- Budgets written in a prompt are ignored. TaskRail's limits live outside the model and are checked before each call.
- Subscription and API spend are different economies. The ledger keeps them apart, never invents a subscription's consumption, and labels every figure
  `observed`, `calculated`, `reported`, `estimated` or `unavailable`.

## Quickstart (about two minutes, no account needed)

```bash
git clone https://github.com/dodge1218/taskrail-cli taskrail && cd taskrail     # URL may change when the project is published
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

## How it fits together

```mermaid
flowchart LR
  U[you or any agent] -->|CLI or MCP| R[rails: spec, budget, checks, gates]
  R --> W[worker command]
  W --> P[proof packet: checks run by TaskRail]
  P --> G{human approval gate}
  R --> RT[router]
  RT --> A[API key lanes]
  RT --> S[subscription CLI lanes]
  RT --> F[free lanes]
  A --> L[(JSONL ledgers)]
  S --> L
  F --> L
  L --> RES[resource accounting: weekly report, labelled quality]
```

The core is runtime-agnostic. Runtime-specific code sits in adapters: the MCP server (a thin wrapper over the same CLI), provider lanes, and transcript
readers for Claude Code and Codex. Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Use it from an agent (MCP)

```bash
claude mcp add taskrail -- taskrail-mcp          # Claude Code
codex mcp add taskrail -- taskrail-mcp           # Codex CLI (non-interactive runs also need the tool approved)
```

Any MCP client can launch `taskrail-mcp` over stdio; the current directory is the project. Tools: `init, new, use, tasks, status, context, run, proof, review, gate`.
`approve` is **not** exposed, so an agent cannot approve its own work. See [docs/MCP.md](docs/MCP.md).

## Providers and accounts

`taskrail-onboard` writes `~/.taskrail/router.json` and shows each lane's state. Lanes: API keys (OpenAI, Anthropic, any Anthropic-compatible endpoint),
subscription CLIs you have already logged into (Codex, Gemini via `agy`), and the same CLI on another machine over ssh. Keys come from environment variables
or files you name; TaskRail never stores keys or CLI login tokens. Examples: [docs/PROVIDERS.md](docs/PROVIDERS.md).

## See what you spent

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

A subscription's allowance is shown only when the provider exposes it (Codex does, in its session logs); otherwise it says `unavailable` rather than guess.
Weekly windows, credits and reconciliation of duplicate records: [docs/RESOURCES.md](docs/RESOURCES.md).

## What is ready, and what is not

| area | status |
|---|---|
| rails (spec, checks, proof, approval gate), interrupted-run recovery | alpha; tested on Windows and Linux |
| router, subscription and API lanes, ledgers with quarantine | alpha |
| MCP server (tools only) | alpha; tested with an independent client; no resources, prompts or sampling |
| resource accounting | alpha; Codex allowance telemetry is observed, Claude Code's is not available locally |
| bounded context, guarded execution, interrupts, economic routing | **experimental, off by default; the experiments below did not show a benefit** |
| OpenClaw integration | not started; TaskRail does not depend on it |

Platforms: Windows 11 and Linux (Mint 22.1 and 22.3) were validated by clean install, real inference and the full suite; macOS is exercised in CI only.
See [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md). TaskRail is **not a sandbox**: specs and checks run as shell commands, so run untrusted work in a container or VM.

## Measured results, including negative ones

| experiment (one model, small synthetic tasks) | finding |
|---|---|
| guarded execution pilot, 240 runs | removed no requests on short tasks; slightly more tokens |
| bounded context vs long context | about 73% fewer tokens per run, but success was not shown non-inferior (44/60 vs 46/60) |
| bounded context, fewer calls | the four targets were not jointly met |
| supervision policies (interrupts, reviews), 270 runs | **no policy beat the unsupervised worker**; results hit a ceiling; the best-resourced policy cost 2.7x per success; we also found defects in our own task and detector (see the follow-up) |

These are small, single-model results and say little about other workloads. Reports, raw data and frozen designs: [docs/research/](docs/research/) and `bench/`.

## More

[Troubleshooting](docs/TROUBLESHOOTING.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Release notes 0.1.0](docs/RELEASE_NOTES_0.1.0.md) ·
[Policy gates](docs/POLICY-GATES.md) · [Adapter contracts](docs/ADAPTER-CONTRACTS.md)

```bash
python -m unittest discover -s tests          # tests
python scripts/release_check.py               # build, clean install, isolation, budget and platform-evidence checks
python scripts/mcp_conformance.py             # independent MCP client probe
```

MIT licensed. Third-party attribution: [NOTICE](NOTICE).
