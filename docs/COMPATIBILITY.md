# Compatibility and release acceptance

Scope of every claim below: **demonstrated** means a recorded run, with evidence files in `docs/evidence/`; **not demonstrated** means nobody has run it. Nothing here claims universal compatibility.

## Three different things called "integration"
| level | meaning | who controls the agent | TaskRail's role |
|---|---|---|---|
| **A. Tool invocation** | an agent or script calls TaskRail commands (CLI or MCP) and gets results | the agent | a library of rails the agent may use |
| **B. Runtime control** | TaskRail's supervisor or router steers a worker that it launched (`taskrail-router`, `bounded.py`, interrupts) | TaskRail | TaskRail runs the loop for API models and CLI lanes it starts |
| **C. Full orchestration** | TaskRail plans, dispatches, verifies and gates multi-agent work end to end | TaskRail | not claimed beyond the research prototypes in `docs/EXP*_RESULT.md` |

Only level A is demonstrated across runtimes. B is demonstrated for the router's own workers (Windows, Linux host A, Linux host B) and for a Codex CLI lane launched by the router. C is not claimed. An agent that calls `taskrail_status` is not "controlled" by TaskRail; the MCP server cannot observe or steer it.

## Architecture boundary (audited 2026-12-19)
Runtime- and provider-specific code, and where it lives. Core means: needed by every user and free of any one runtime.

| code | location | status |
|---|---|---|
| ledgers, specs, gates, proofs, state | `ledgerio.py`, `cli.py` | core, runtime-agnostic |
| MCP stdio server | `mcp_server.py` | thin adapter: shells to the same CLI (`python -m taskrail.cli`), so MCP and terminal share one implementation by construction |
| router providers (OpenAI, Anthropic, CLI lane) | `router.py`, `routing.py` | provider adapters inside the core package; selected by config, none mandatory |
| Codex subscription provider | `codexpro.py` | adapter; imported lazily only when an account asks for `usage_format: codex` |
| Claude Code and Codex transcript parsers | `audit.py`, `resources.py` (`ingest_claude`, `ingest_codex`) | adapters living in core files: they read local logs only, are optional at run time, and are the main candidates to move under a `taskrail/adapters/` package (not done: would change import paths of tested code) |
| onboarding login helpers | `onboard.py` | adapter-like, calls `codex login`, `gemini` etc. via their CLIs |
| OpenClaw | `setup_openclaw.py`, `isolation.py`, `openclaw.py` (receipts) | optional adapters over OpenClaw's command line; nothing imports or requires OpenClaw (row updated 2026-12-23; there was no integration at the audit) |

No core module imports a runtime SDK. TaskRail installs with no third-party dependencies (verified on three machines below) and runs with none of Claude Code, Codex or OpenClaw present.

## Demonstrated invocation paths (same implementation, `taskrail` from this repo)
| path | how | result |
|---|---|---|
| standalone terminal | `taskrail init/new/status`, `taskrail-router`, `taskrail resources` | Windows, Linux host A, Linux host B: pass |
| independent MCP client | `scripts/mcp_conformance.py`: a stdlib JSON-RPC client written from the spec | 16 checks pass on Windows, Linux host A, Linux host B |
| Claude Code | the registered `taskrail` MCP server, live sessions: task made, wrong script result rejected, corrected by a `claude -p` worker, verified | pass on Windows (2.1.357), Linux host A (2.1.353) and Linux host B (2.1.341). Asked without the name TaskRail, it did a small job itself, without TaskRail |
| Codex CLI | `codex exec -c mcp_servers.tr_probe.command=... default_tools_approval_mode="approve"`, model asked to call `taskrail_status` | pass on Windows (codex-cli 0.179.0) and Linux host A (0.177.3); the call reached TaskRail and returned its real output. Not run on Linux host B |
| OpenClaw | `taskrail setup-openclaw`, then tasks from OpenClaw's chat through MCP (row updated 2026-12-23) | demonstrated on OpenClaw 2026.12.16, Windows and Linux ([OPENCLAW.md](OPENCLAW.md)); other versions untested |

Findings from this audit, fixed in the canonical core: the MCP server had no way to initialize a project (added `taskrail_init`); an MCP argument that began with `-` (for example a check command) was parsed as a flag (now passed as `--flag=value`); `taskrail-router --task "text"` crashed with a traceback instead of explaining that it takes a file.

## Linux validation (clean installs, not CI)
Candidate under test: commit `53299fc` on branch `audit` (the exact tree, shipped as `git archive` and installed with the commands below).

| | Linux host A | Linux host B |
|---|---|---|
| OS | Linux Mint 22.1, kernel 6.8.0-147-generic | Linux Mint 22.3, kernel 6.8.0-155-generic |
| Python / pip | 3.14.6 / 26.1.2 | 3.12.3 / 24.0 |
| hardware context | 4 cores, load about 0.1 | 8 cores, load 5 to 6.8 during my work (existing scientific jobs: **not interrupted**; every command ran under `nice -n 19`; the full suite ran single-threaded; load never exceeded 6.8; no job was killed) |

Exact commands (identical on both; `$W` is a new directory, nothing existing was modified; `~/.taskrail` was never touched, an isolated `TASKRAIL_HOME` was used):
```
scp tr.tgz HOST:/tmp/tr-val.tgz                      # tr.tgz = git archive of the candidate commit
W=$HOME/tr-validation-fin; mkdir -p $W/src && cd $W && tar xzf /tmp/tr-val.tgz -C src
python3 -m venv venv && ./venv/bin/pip install ./src          # no dependencies are downloaded: stdlib only
./venv/bin/taskrail --help                                   # CLI
cd src && PATH=$W/venv/bin:$PATH python scripts/mcp_conformance.py --server "$W/venv/bin/taskrail-mcp"
PATH=$W/venv/bin:$PATH python scripts/portability_probe.py
PATH=$W/venv/bin:$PATH python -m unittest discover -s tests -q
```
Results at `53299fc`:

| check | Linux host A | Linux host B | Windows 11 (3.13.15) |
|---|---|---|---|
| clean install, entry points, `taskrail --help` | pass | pass | pass |
| unit suite | 273 run, OK, 5 skipped, 94 s | 273 run, OK, 5 skipped, 141 s | 273 run, OK, 2 skipped, 326 s |
| MCP conformance (independent client) | 16/16 | 16/16 | 16/16 |
| portability probe | 6 pass | 6 pass | 5 pass, 1 skip (read-only dir: POSIX only) |
| real inference through TaskRail's router on the authorized prepaid Codex (ChatGPT login) lane, no API key in the environment | "READY"; 16,504 tokens booked as `observed`, $0 cash | "READY"; 19,068 tokens booked `observed`, $0 cash | earlier Codex runs in this branch |
| Codex CLI calling TaskRail over MCP | pass | not run | pass |

Skipped tests on Linux, with reasons: 2 are Windows-only, 1 needs a `.cmd` wrapper, 1 needs `TASKRAIL_VENDORED_LEDGERIO`, 1 needs a live ledger file. The portability probe covers: 6 concurrent processes appending 720 rows (none lost, torn or duplicated); a writer killed with SIGKILL mid-append (ledger stays readable, the next append works); a CLI lane with a timeout and a grandchild process (returns in about 4 s); a home path with spaces and non-ASCII characters; a read-only home (clean error, exit 2).

Weekly resource accounting on Linux: the footer after the real inference run showed observed tokens, `$0.00` marginal cash and "API-equivalent: unavailable" (no price for the model), the weekly window, and `Data quality: partial`. Provider allowance percentage was **unavailable** in the isolated home (no Codex session ingest was configured there); on Windows, with `--codex` ingestion, allowance and reset are observed from Codex's own telemetry.

Inference notes (not TaskRail faults, recorded so the next run does not repeat them): Codex on both Linux hosts has a default model (different on each host) that its ChatGPT login rejects; TaskRail correctly booked 0 tokens and surfaced the error. The runs used `-m gpt-5.6-luna` in the lane's `cmd`. Cost: two requests of about 16 to 19 thousand tokens on prepaid subscriptions; no metered or API-key inference.

## Portability defects found and fixed in the canonical core
1. CLI lanes used `subprocess.run(timeout=)`: on Windows a grandchild kept the pipes open and the caller hung (observed: still blocked at 45 s); on POSIX the grandchild was orphaned and kept running. Now `shell.run_tree` kills the whole tree (Windows: `taskkill /T`; POSIX: process-group `SIGKILL`). Tests added; probe passes everywhere.
2. The run footer showed "Processed tokens: 0" for a short run: ledger timestamps have one-second resolution, so the run's own row sorted before the run's start. `since` is now floored to the second.
3. The footer needed a configuration file to read any ledger; with none it reported nothing. It now defaults to the router ledger in the home.
4. A subscription CLI lane with `$0` rows was labelled "free tier". The router's own account flags (`subscription`, `paid`) now decide the mechanism when `resources.json` is silent.
5. A read-only `TASKRAIL_HOME` ended in a traceback for `taskrail resources`; it now exits 2 with an explanation.
6. MCP: no `taskrail_init`; `-`-prefixed values parsed as flags; `--task` of a non-file crashed.
All were fixed once, in this tree. There are no platform-specific forks.

## Not verified (remaining limitations)
* **OpenClaw**: not part of this validation of `53299fc`. It was tested later on 2026.12.16 only, see [OPENCLAW.md](OPENCLAW.md).
* Codex CLI on Linux host B as an MCP client: not run.
* Codex CLI 0.179.0 on Windows (`codex exec`, private configuration, workspace-write sandbox): rejection, correction by a `claude -p` worker and verification passed in 2 of 2 runs, one of them only at the second correction. Without the `[windows]` sandbox setting the run was read-only and stopped at the rejection ([MCP.md](MCP.md)). Not run on Linux.
* The MCP server offers tools only (no resources, prompts or sampling). It negotiates the protocol version among 2025-06-18, 2025-03-26 and 2024-11-05 and answers other requests with the newest it supports.
* Interrupted multi-step execution is tested end to end with real processes (`tests/test_recovery.py`: SIGKILL of the runner, detection, event and checkpoint, re-run; refusal of a second concurrent run; timeout with a grandchild). The worker left behind by a killed runner is reported by pid, not killed automatically (pid reuse makes that unsafe).
* Provider weekly allowance telemetry exists for Codex only; Claude Code exposes none locally.
* Only Python 3.12, 3.13 and 3.14 were exercised here; CI covers the declared matrix. macOS: see the next section.
* Machines are named only as Linux host A and B.

## macOS
**Not verified on a Mac for this version.** The last native run is hosted CI (`macos-latest`, Python 3.10 and 3.12, 2026-12-20) on an earlier development version, before process trees, lanes on another machine, redaction and authorization had their present form.

To verify on a Mac: `bash scripts/verify-macos.sh` (about three minutes, no sudo, temporary HOME; `--full` adds the suite). It prints PASS or FAIL per check and writes one JSON file; only a file with `"native_macos": true` is evidence for macOS.

Tested on Linux only, as a stand-in: the suite with Python reporting `darwin`, no `/proc` and no child subreaper, bash 3.2 as `sh`, the BWK awk, no `setsid` or `timeout`, and a linked temporary folder; the script for lanes on another machine also from a zsh login shell. This shows that TaskRail's own macOS branches work, not that macOS answers as assumed. Not covered without a Mac: Apple's `ps`, `perl` and `env`, signals and process groups of the macOS kernel, a file system that ignores case, Python builds from python.org and Homebrew, privacy prompts and app sandboxes, `launchd`.

Known limits there:
* A process that detaches completely (new session, parent gone) is not found, locally or on a Mac used as a lane's host. If it holds the command's output open, TaskRail keeps the output, says that a process was not found and goes on.
* On a lane's host with neither `perl` nor `setsid`, a process still running after the command ended normally can be missed.
* On a file system that ignores case, a path must be written as the folder is: another spelling is refused, not accepted.

## Release acceptance (blocking)
A release requires all of: `scripts/release_check.py` 100% (includes the platform-evidence rows: `windows`, `linux-host-a`, `linux-host-b`, each with MCP and portability results and no FAIL, regenerated for the release commit); the full suite OK on Windows and on at least one Linux clean install; CI green on every matrix job; no unverified compatibility claim in the README. Re-run the commands above for the release commit; evidence from an older commit does not count.


## 0.2.0 evidence status
- Regenerated for 0.2.0: `windows-*` and `linux-host-a-*` (clean venv, `pip install .`, `scripts/mcp_conformance.py`, `scripts/portability_probe.py`, `scripts/release_check.py` 35/35, `examples/first_run.py`, `examples/verification_demo.py`). The full suite (369 tests) also passed from a plain checkout on Linux with Python 3.14 and 3.12, and on Windows with Python 3.13.
- **Not regenerated:** `linux-host-b-*` still holds the 0.1.0 results. That host was busy with an unrelated long computation and was deliberately left alone. The release-check row passes because the file exists with no FAIL, which says nothing about 0.2.0 on that host; no claim about 0.2.0 on it is made.
- A clean-checkout run is what found that several new tests and the demo spawned `python -m taskrail.cli` in a temp directory without making the package importable; they passed locally only because of an editable install. Fixed before release.
