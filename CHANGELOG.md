# Changelog

## 0.2.2

A security and hardening release. Please update. Nothing has to be converted; these things behave differently:

- **A yes counts only in a terminal.** `taskrail authorize --request ID` is the only way to allow a worker or a check. TaskRail no longer asks through the chat client's own prompt, and a yes that 0.2.1 took that way no longer counts: answer the request again in your terminal. A no in the chat still counts.
- `taskrail init` and the MCP tools that call it change nothing that exists. They create only what is missing.
- A task file that holds another task than its name says is refused by every command.
- An approval also covers what kind of entry a deliverable is. A file or folder replaced by a link, also to the same content, needs a new check and approval. Approvals of plain files and folders stay valid; for deliverables that are or contain links, verify and approve again.
- Files a worker delivers, from a private copy or from the OpenShell sandbox, are written through folders that are held open meanwhile, never through a link.
- An approved script stays unchanged while it runs. Windows: it is locked, and refused when it is reached through a link inside the project. So an approved command can no longer rewrite the script file it names (a formatter started as `black app.py`): name the folder instead. Linux and macOS: a script that other users could change is refused, with the folder to correct.
- Paid router calls stop when the spend ledger is gone, shorter or changed in its earlier part. Restore it, or accept it as it is with `python -m taskrail.ledgerio accept LEDGER --note "why" --haircut-usd N`. The amount you accepted is remembered with the ledger's checkpoint, not only beside the ledger.
- `stats --import-ledger` refuses rows with impossible amounts, and a row that another ledger already brought.
- `taskrail-audit` reads only regular files and follows no links below the folder you name, has total limits (`--limit`) and says when it read only a part, refuses a linked output folder, and counts malformed spend rows instead of stopping.
- `ps` and `taskkill` are started from the system folders, without this process's environment.

## 0.2.1

- Tasks can demand an OpenShell sandbox (`--isolation openshell`, `taskrail isolate`): the worker starts only in the sandbox you confirmed, only declared files come out, and refusals are part of the verdict. [docs/OPENSHELL.md](docs/OPENSHELL.md)
- New README, [PROTECTIONS.md](PROTECTIONS.md), [scoreboard](docs/SCOREBOARD.md) and [handbook](docs/HANDBOOK.md). Older benchmark figures (73.5%, 48%) are replaced by the latest repeat.
- MCP: `taskrail_do` does a whole job in one call: task, permission, worker, check and one correction with the check's reason. Before, an OpenClaw agent needed about 14 model calls for the same steps. Every refusal is unchanged.
- MCP: `taskrail_do` also starts a worker you allowed only as an exact command. Before, it said that no worker is known.
- MCP: the server's instructions are shorter (OpenClaw repeats them with every tool it describes), and so is the OpenClaw skill.
- `setup-openclaw` gives TaskRail's server its own time limit of 16 minutes per call. Before, OpenClaw stopped waiting after 120 seconds, also when the worker was still at work.
- OpenClaw skill: the agent shows the numbered list of TaskRail also when you ask to see the permissions first. In a live run it had written a list of its own, which TaskRail could not record.
- The time limit of a task now also ends the work of an OpenClaw worker: it is passed on as `--timeout`. Before, TaskRail stopped only the OpenClaw client, and the agent went on in the gateway after the limit.
- Permissions: an agent can ask with one numbered list (`taskrail_permission`) and a person answers `all`, `1,3` or `all except 4`, in the client's own prompt or with `taskrail authorize --request ID`. The agent goes on with the rest. A refused worker or check stays refused in every task. An answer holds for this task only, unless you add `for N days`.
- `setup-openclaw --ask-before-worker`: a yes holds for one start. Before, `taskrail authorize` allowed the worker for 90 days.
- `authorize --check` or `--command` no longer extends the end date of what was allowed before, and running `setup-openclaw` again no longer resets limits you had set.
- `authorize --show` marks a program or script that changed since you allowed it, and says what TaskRail does not control.
- `run` says how the worker ended: `Worker finished (exit 0). Not checked yet.`, `Worker CRASHED (exit 1): <its last error line>` or `Worker STOPPED: time limit of 3 s reached.` Before: "finished as idle / blocked / killed". Values of secret-named variables, known key shapes and long random-looking strings are removed from the error line; a short, word-like password cannot be recognised. The state names in JSON are unchanged; `last_run` also has `ended` and `error`.
- Unknown settings in `router.json` are refused by name before a key is read or anything is sent. Before, `base_url` on an OpenAI account was ignored and the key went to api.openai.com. Comments (`_name`, `note`, `notes`, `comment`, `description`) stay allowed. The settings are listed in `docs/PROVIDERS.md`.
- The offline check of the recorded OpenShell runs no longer takes minutes on Macs where looking up the name of the machine is slow.
- The example in the README works when typed as it stands on Linux, macOS and Windows, and shows its real output. A test runs it.
- A failed optional check no longer blocks `proof --strict` and `approve`, as documented; `proof`, `verify`, `review` and `status` name it. Required checks block as before. When the checks pass but the worker ended with an error, `proof --strict`, `approve` and `verify` say that this is what is missing. Two checks with the same name (`--check "cmd:python a.py" --optional-check "cmd:python b.py"`) keep their own results; before, the last one counted for both, so a failed required check could be shown as verified.
- `status` and `tasks list` show a verdict (verified, failed, partly done, not verified, stopped, crashed, refused, over budget) and the next step. JSON: new fields `verdict` and `next_step`.
- `status` no longer says `verification: verified` next to `verdict: not verified`, for example after a changed budget: it says that the earlier verification is out of date.
- MCP: when no worker was started (refused or put off), `taskrail_run` says so. Before, its next step was `taskrail_proof`.
- Before a check or a new start, TaskRail ends the OpenClaw session of an earlier worker with the approved program. For an agent it now does so only while that program and its script are unchanged since you approved them or ran `setup-openclaw`.
- `authorize --show` also lists what you refused and TaskRail cannot enforce (such as reading or changing files), and lists refusals also when nothing is allowed. Before, both were missing.
- `taskrail help` says that `/taskrail` works in OpenClaw after `setup-openclaw`.
- `python scripts/lint.py` is the lint step of CI and of a local check: it also reads Python scripts without a `.py` ending and files with unusual names.
- `run` makes the context list itself when a task has none, and says so. An existing list is not replaced.
- `taskrail-router`: a refused key (HTTP 401) and other provider or network errors are one sentence with what to do, not a Python traceback. The provider's own text is left out when it is about keys.
- `taskrail-onboard` calls a lane ready only if the router would accept a run on it: a missing price, model, limit or an unknown setting, and a used-up budget are named. It shows the address that receives each key.
- `taskrail new --max-usd N`: a dollar limit for a task, next to `--max-tokens`. The router checks it before each call, `taskrail-usage-wrap` after each call (Claude) or turn (Codex, OpenClaw). `docs/WORKER_USAGE.md` says what happens when the work needs more. Amounts say whether they were billed, covered by a subscription, or unknown. `run` says before the start when the limit cannot stop a worker.
- "Keep it under $4" works through an agent: `max_usd` in `taskrail_new`, the numbered request shows the limit and when it is checked for this worker, an OpenClaw worker is booked when its turn ends, and no MCP tool raises the limit.
- `taskrail budget` shows and changes the limits of a task. Before, messages said to raise `--max-tokens`, but no command could.
- A task that passed a limit says `OVER BUDGET: 378 of 300 tokens used, ...` next to its verdict in `run`, `proof` and `status`, and `over_budget` in their JSON. Before, it showed only "verified".
- Example lanes: `taskrail_plan` says how many sessions the budget covers and names the weekly-quota guard; `taskrail_start` refuses at once when that guard would refuse every session.
- Example lanes: a stopped run deletes its OpenShell sandboxes, and `taskrail_stop` or `taskrail_result` does it for a run that was killed. Before, they stayed. Only sandboxes of the run's own sessions are deleted, also while another run is going on; any other new one is named and stays.
- Windows: a row of the spending ledger could overwrite another one when a very busy machine kept a writer waiting for the lock for 10 seconds. Appending is now one step of the system.
- Windows: an interrupted run (Ctrl-C) now waits until the processes it stops have really ended. Before, it went on a moment too early, and their folder could still be in use.
- Windows: when a worker or OpenClaw is a `.cmd`/`.bat` file TaskRail cannot replace by its program, an argument that cmd.exe would interpret (`C:\work\A&B`, `%`, a line break) is refused before anything starts, and the message names the program to use. Other arguments work as before.
- Windows: a worker installed with npm (OpenClaw, Codex, Claude: a `.cmd` file) gets its instructions unchanged. Before, TaskRail refused instructions with a line break, a quote, `%` or `&` for the approved OpenClaw worker, and `taskrail-usage-wrap` let cmd.exe change them.
- `taskrail`, `taskrail-audit`, `-resources`, `-codex` and `-bench` no longer stop with `UnicodeEncodeError` when a folder or goal has characters the output cannot show (Windows, output to a pipe or file); they print `\uXXXX`.
- `setup-openclaw` passes folders moved with `TASKRAIL_AUTH_DIR`, `TASKRAIL_HOME` or `OPENCLAW_*` to the server OpenClaw starts; before, that server found no permission although `--verify` said "Ready." It also no longer takes a registration for `shop2` as one for `shop`.
- macOS and BSD: background processes are also found with the `ps` of the BSDs and where `ps` is not permitted. When a detached process that cannot be found there holds a command's output open, the output is kept (it was lost) and `usage_wrap` returns (it waited until the process ended). `scripts/verify-macos.sh` checks TaskRail on a Mac.
- Workers of one run share its token limit also when they run at the same time: each reserves before it starts. `taskrail-usage-wrap` reserves all that is left unless it gets the new `--max-tokens N`; a second one started meanwhile is refused (exit 3), and so is one after a worker that gave no count. A CLI account that starts `taskrail-usage-wrap` itself reserves nothing twice (`"usage_format": "self"` when a script hides the wrapper).
- Use that the worker of an interrupted run reports later is counted. Run ids end in a random part. An infinite or undefined token count is never a measurement.

- MCP: when only worker commands are approved, the server says to use `command`; before, it told the agent to send `instructions`, which were then refused. `authorize --worker` refuses Claude Code and Codex, which it can only start wrongly, and names `--command`. The `taskrail` skill and `docs/MCP.md` describe the task steps for Claude Code.
- `scripts/verify-taskrail.sh` works again: it checks the installed programs end to end (Linux, macOS, Git Bash) and names the step that failed. The unit suite runs only with `--with-tests`.
- The self-check of `setup-openclaw`, the OpenClaw smoke test and the demos remove their temporary folders, also when they fail.
- Token use of workers: a run is now `measured` (also a measured 0), `at least N`, `not reported` or rejected, in `run`, `status`, `proof`, `review` and their JSON. Before, a run without a report was shown as 0 when the task had no token limit, and `taskrail-usage-wrap` wrote 0 when Codex or Claude gave no usage.
- Several model workers in one run (a retry loop, an escalation to a higher tier) add up; before, the last one overwrote the others and got the whole token limit again. Use reported before an interruption is counted.
- CLI lanes without a token count are shown as not reported in `resources` and `stats`, not as an observed 0. Lanes with Codex usage now report it to the task. An API answer without usage keeps its reservation and is not booked as free.
- `resources ingest` of receipts: a receipt with only a total is counted, two runs with equal numbers are two runs, an impossible number no longer stops the import.
- How a script reports its use, or says that it used nothing: `docs/WORKER_USAGE.md`.
- `taskrail --version` prints the installed version (it was an error before).
- Adaptive supervision: a learned threshold is now the one the decision uses. It was stored per `source:kind` but read per `source`, so a lowered threshold had no effect. Priors can no longer move pinned detectors.
- Linux and macOS: a background process that a command started at the very moment TaskRail listed the processes could be missed and outlive the command. The list is now read again when a process was found exiting.
- A lane on another machine (`host`): its command and everything it started are now stopped on that machine at the time limit and when TaskRail is stopped, killed or disconnected. Before, they went on running there. The task text arrives byte for byte (Windows sent CRLF).
- `usage_wrap` always says when it stopped a process the worker left running (the note could be lost when the wrapper ended first).
- `--max-turns` given on the command line also holds in the `long`, `compact` and `incremental` modes (it was raised to 40).
- Stopping a run (Ctrl-C, SIGTERM) also stops what it started. A run killed while it waits in the hardware queue no longer starts its worker later: the queue's turn first checks that the run still exists. Killed outright (SIGKILL, Task Manager), its waiting place stays until its turn or its waiting limit.
- MCP starts only the worker, checks and limits a person allowed with `taskrail authorize` or `setup-openclaw`; existing MCP users must allow theirs once.
- `queue dispatch --preflight` uses the refusals of the dispatch itself. `setup-openclaw --verify` reports whether TaskRail is really connected.

- `run`, `queue dispatch`, `proof`, `verify`, `approve`, `reject` and `revise` of the same task exclude each other. Before, a slow proof could bring back the older run and erase the token count of a run that finished meanwhile.
- A task is not started again while the worker of its killed run is still running. A verified task is not verified again by files that another task's worker put in place of its own.
- `queue dispatch` receipts: the proof is the one this dispatch made (`proof_ran` is false when none was made), and a dispatch that started no worker no longer reports the output and tokens of the run before it.
- Tasks of one project that run at the same time are kept apart. A task that starts while another one runs works in a private copy of the project; only its declared files come back, and only if nobody changed them meanwhile. Where no safe copy is possible (overlapping or undeclared outputs, more than 10,000 files or 256 MiB, special files, Git worktrees, OpenClaw agents) it is refused and has to wait. A worker that changes files of another task gets no pass, and that task is no longer shown as verified. See `docs/TRUST_BOUNDARY.md`.
- A run that ends no longer makes its task the active one again, so `proof` in another terminal proves the right task. `queue dispatch` proves the task it dispatched. `context`, `run` and `proof` take `--task ID` (MCP: `task_id`).
- Example lanes: every parallel worker session has its own workspace with only its lane, and only that lane's folder is merged. Two runs at once no longer share files, sandbox clean-up or token counts.

Changed
- `taskrail optimize` redacts its report, `--json`, `--out` and `--receipt` too: model, tool and comparison-arm names could carry private text. Names it does not know are shown as hashes. `--raw` opts out.
- Exports meant for sharing are redacted by default with one shared function (`taskrail/redact.py`): `taskrail export`, `queue dispatches export`, `github issue export`, `taskrail-audit`, `stats --export`, savings reports, `taskrail-bench` records. Each says so and what it cannot catch; `--raw` keeps the old content, with a warning. Private records are unchanged. A dispatch export lists its files by relative path. Receipt hashes of `taskrail-bench record` can differ from earlier versions where output contains newly recognised private text.
- `.gitignore` covers credentials, local configuration, private reports, exports, receipts, databases, coverage and editor files.
- `taskrail gate publish` and `gate submit` require declared deliverables and an approval signed with a configured key; `--file PATH` checks the exact files to publish. Approvals made without a key must be made again. `gate merge` and local work without a key are unchanged.
- `taskrail queue dispatch` applies the same checks as `taskrail run`: it refuses a task that is already running or whose success definition was edited, and recovers an interrupted one.

Added
- `discriminating` verification profile: runs the acceptance command on a baseline copy of the deliverable files and on the change; a check that passes both ways is reported as `non_discriminating` (issue #3).
- Optional Zen capacity integration: a compatible `zen` (>= 0.2.0rc2, < 1.0) on an absolute, trusted PATH entry is discovered automatically and consulted before a local worker starts (advisory). `TASKRAIL_ZEN=enforce` defers (exit 75) and runs the worker through `zen queue`; `TASKRAIL_ZEN=off` opts out. Receipts record version, host, allowance and overhead.
- `taskrail allowance` and `taskrail capacity`: economic authorization (authorized, recorded, reserved, remaining, unknown) combined with hardware headroom; the lower limit wins and missing data is reported as unknown.
- `taskrail-audit --period 24h|7d|30d|90d|6m|12m|ytd|all`, `--from/--to`, `--compare previous`, `--json`; coverage with missing intervals (missing history is never counted as zero).
- `TASKRAIL_SHELL=cmd|bash` chooses the shell for checks, workers and hooks.

Fixed
- Budget stop kills the worker's whole process tree on Windows and POSIX (issue #4.1).
- A failed write step can be retried once the workspace changed; an unchanged retry is still refused (issue #4.2).
- Workspaces over the snapshot limit are reported as unknown state instead of a violation (issue #4.3).
- A task whose own output mentions 401 no longer parks the lane as auth-failed; only stderr and the stdout tail are checked (issue #4.4).
- One cached-token convention for Codex and Claude receipts (`input` includes cache reads and writes); Codex cache reads were counted twice (issue #4.5).
- At the turn limit the final request carries pending tool outputs (OpenAI) and keeps roles alternating (Anthropic); a failure there stops cleanly (issue #4.6).
- `TASK_ID_RE` anchors with `\Z`; `run_cli` temp files are created after the reservation and always removed; the `ledgerkit/` default scope prefixes are gone.
- Windows: acceptance checks, worker commands, notification hooks and the built-in dry-run adapters run through Git bash when present instead of cmd.exe, and no longer call `python3` (issue #5).
- The impact store follows `TASKRAIL_HOME`.
- Hardening: provider key variables configured for a lane are never passed to tool commands, even when exempted or set again by your shell profile; malformed verification-log lines are skipped and counted instead of aborting `verify`; the MCP server confines `taskrail_context` to its working directory and stops a call after `TASKRAIL_MCP_TOOL_TIMEOUT` seconds (default 900); `verify`/`approve` note when checks were written from a launched context.
- Hardening (from an independent code review of the trust boundary): `git` run for the `discriminating` profile and the `ssh` client no longer receive signing material; with a seal directory, a deleted contract can no longer be silently re-frozen from an edited task; `taskrail reject` refuses inside a launched context; state files and records that are not valid JSON (or are nested too deeply) are refused with a message instead of raising; the credential probe in `taskrail-onboard` is started without signing material.
- Hardening: task ids reject trailing dots and Windows device names; the file tool also denies `.env~` backups; the transcript auditor skips records of unexpected shape instead of aborting.
- Token totals: cache writes were counted twice when router ledger rows were imported into `taskrail resources`, and shown as fresh input as well as cache writes in `taskrail stats`. Billed dollars were not affected; reference values for lanes without an invoice were too high. Receipts now carry `cache_write` (and `cache_write_1h` for Claude), one-hour cache writes are valued at their own rate, OpenAI cache writes are priced, and a reservation assumes the whole prompt may be written to the cache. Rows imported earlier keep the old split until `taskrail resources ingest --rebuild`.
- Hardening: whole-workspace approvals also cover Git hooks, attributes and configuration, and `approve` lists what is not covered; links to directories inside a declared deliverable are bound; `TASKRAIL_SEAL_KEY` needs at least 16 bytes; on Linux, stopping one of several parallel read-only steps no longer stops the others (they take turns).
- Hardening (from a second inventory of the code): with a seal directory, neither `run` nor an older contract version can replace the newest sealed contract; a worker usage file or output line that cannot be parsed no longer crashes the run or the usage wrapper, and the wrapper's budget stop also reaches processes whose parent has exited; on Windows a program in the current directory is no longer started in place of `git`, `gh` or `cmd`; login helpers and supervisor checks start without keys; ledger rows are written completely or reported as failed, and the first reservation after a torn row is refused; two sessions on one guarded task take turns; the file tool denies more secret files and their backup copies; evidence files, ledger rows and MCP lines of any content are rejected instead of raising; a claims file without claims is inconclusive in the `sources` profile; usage meters and `--accept-cmd` have time limits.
- Hardening (from the review of the two items above): `taskrail contract freeze` never seals a contract file whose checks differ from the task's, and it prints the check commands; the Git settings an approval covers include `pushRemote`, included files, configured hook directories, submodules, worktrees and a repository around the workspace, and unclear Git settings make a whole-workspace binding fail instead of being skipped; a guarded session's counts and completed writes cannot be reset through its state file; an impossibly large token count stops at the budget; the usage wrapper no longer waits for a background process that holds its output open and stops what the worker left running (`TASKRAIL_KEEP_BACKGROUND=1` keeps it); reservations on every metered lane cover a prompt written to a cache.
- Task files are replaced in one step: a reader no longer sees an empty file while TaskRail writes, and a crash at that moment cannot damage the task.
- Pinned interrupt detectors now stay pinned when outcomes are logged under `source:kind` labels (as the bounded supervisor writes them); before, `Thresholds.adapt` could move `template_nonconformance` and `command_failing`.

## 0.2.0 (alpha)

Pre-1.0 minor release: new commands and files, and **intentional behavior changes** listed below. See [docs/MIGRATION_0.2.md](docs/MIGRATION_0.2.md).

Behavior changes (intentional, documented)
- **Default dependency gate is now `verified`** (was `proof_ready`). A proof packet existing no longer lets a dependent task start; the dependency must have a fresh `verified` result. Restore the old behavior with `taskrail policy set --dependency-gate proof_ready` (still available, no longer the default).
- **`taskrail approve` refuses `failed` verification, and refuses `inconclusive` or stale verification unless `--accept-unverified --note "why"`** is given (recorded as a human decision). A task with no mandatory acceptance check can no longer be strict-green.
- **`proof --strict` now also requires `verified`** (a pending manual mandatory check is inconclusive; use `--optional-check` for advisory checks).
- **Approvals are bound to the verified state** (contract, deliverable digests, policy); `taskrail gate` blocks when they changed. Approvals recorded before 0.2.0 have no binding and must be repeated.
- Task ids are validated everywhere (`[A-Za-z0-9][A-Za-z0-9._-]{0,127}`, no `..`).
- Guard-state directories are keyed by a hash of the canonical root and task (previous directories are not reused; per-task guard memory restarts).

Added
- Acceptance contract frozen at `taskrail new` (versioned, hashed; `taskrail contract show|freeze`); `run` refuses to dispatch when the success definition was edited.
- `taskrail verify` (`status`, `attest`, `packet`, `profiles`, `plan`), verification levels L1-L4, `--deliverable`, `--optional-check`, `--level`, `--consequential`, `--verification-plan`.
- Eight verification profiles (`taskrail/profiles.py`): tests, ci_commit (exact commit), numeric_recompute, outputs_complete, reconcile, artifact, sources, checkpoint.
- **Correct stop**: `--stop-condition`, `taskrail verify stop`, `verify attest --subject stop`; status `stopped` (exit 3), never approvable, never satisfies a dependency gate.
- Optional external sealing: `TASKRAIL_SEAL_DIR` and `TASKRAIL_SEAL_KEY` ([trust boundary](docs/TRUST_BOUNDARY.md)).
- `examples/verification_demo.py`, `bench/verification_bench.py` (23 synthetic cases, zero inference), documents `docs/VERIFICATION.md`, `docs/TRUST_BOUNDARY.md`, `docs/REVIEW_RECONCILIATION.md`.

Fixed (from the independent static review; see the reconciliation)
- Spend caps: the cap check and the reservation are one atomic step under the ledger lock; a guarded write fails closed if the lock cannot be taken; a crashed partial ledger line no longer corrupts the next row.
- Guard state: unreadable or wrong-shaped state fails closed instead of resetting limits; atomic saves; write-ahead intent for non-idempotent writes (an interrupted write halts as indeterminate instead of re-running).
- Audit ingestion: tolerant of unexpected JSON shapes, skips records over 8 MB, never reports log-derived model strings that are not identifier-like.
- File tool: more secret-name variants denied, reads bounded to 2 MB.
- Protected context: headings, list items and table rows are scanned; earlier reads are pruned only on identical content or a later write; the frozen contract is the authoritative obligation source.
- CI workflow: no duplicate runs on `audit`/`proof-lab` pointer branches; superseded runs are cancelled.

## Unreleased (earlier items)

- Fix: `pid_alive` on Windows declared no ctypes prototypes, so a 64-bit process HANDLE could be truncated; the one unexplained access violation seen on windows-latest/3.10 is most likely this. Prototypes are now explicit and a test covers it.
- Proof Lab statistics: paired intervals (Newcombe paired Wilson for success, paired bootstrap for tokens and cost), `--block` pairing, declared non-inferiority margin; overlapping unpaired intervals are never read as equivalence.
- OpenClaw: read-only ContextClaw receipt ingestion (`taskrail resources ingest --contextclaw`), a documented MCP registration, an independent completion-receipt example and one end-to-end demonstration (see docs/OPENCLAW.md for what is and is not demonstrated).
- GitHub issue form for benchmark results.

- Proof Lab (alpha): versioned benchmark schema, `taskrail-bench` (record, export, validate, summarize, tables), 5 normalized experiment submissions (798 primary executions plus one follow-up), generated results tables, one-prompt contribution flow, PR template, CI job, zero-cost demo, domain profiles (security, science, model vetting).

## 0.1.0 (release candidate)

First public release. Alpha: the interfaces may change.

Added since the internal builds
- **Resource accounting** (`taskrail resources`, `docs/RESOURCES.md`): a unified, idempotent, concurrency-safe ledger of subscription, metered, promo, free and local usage with
  provenance labels, weekly windows, credit tracking, duplicate reconciliation and an auditable explanation of every total. Opt-in economic lane ordering that never falls through to metered billing.
- **Codex subscription provider** (`taskrail codex`): login and plan verification through the official CLI, real token booking for Codex lanes, a validation gate.
- **Interrupted-run recovery**: a run that is killed no longer leaves the task `running`; it is detected, recorded and re-runnable; concurrent runs of one task are refused.
- **MCP**: `taskrail_init`, protocol-version negotiation (2025-06-18, 2025-03-26, 2024-11-05), `--flag=value` argument passing, and an independent conformance probe.
- **Portability fixes** found by clean installs on Windows and two Linux hosts: whole-process-tree kill on timeout (`shell.run_tree`), run footer counted the run's own first-second spend,
  zero-config footer reads the router ledger, subscription lanes are no longer labelled free, clean errors for unwritable homes and non-file `--task`.
- Experiments 2 to 4 with their data, including negative results (`docs/research/`). Experimental mechanisms (bounded context, guarded execution, interrupts) stay off by default.
- Docs reorganised: README, architecture, MCP, providers, troubleshooting, compatibility with recorded evidence; research material moved to `docs/research/`.

Known limitations: not a sandbox; MCP offers tools only; Claude Code exposes no allowance telemetry locally; macOS is CI-tested only; OpenClaw integration is not started.

## Earlier internal builds (included in 0.1.0)

- `taskrail-audit`: decision-reuse headroom metric (ceiling, Claude only); docs/research/HARNESSMM_INTEGRATION.md compares HarnessMM with TaskRail.

- `taskrail-audit`: local, read-only, streaming audit of Claude Code and Codex transcripts (dedup, cache write/read/rebuild analysis with the TTL read from the usage records, fixed-prefix and growth, repeated tool calls, subagent cost by model, latency). Writes sanitized Markdown and JSON; no network, no credentials, no model calls. Docs: `docs/research/AUDIT_METHOD.md`, `docs/research/AUDIT_REPORT.md`, `docs/research/case-study/`; example output in `examples/audit/`.

- Router: Anthropic API adapter; policy routing across accounts (free key, subscription CLIs, API keys) with a
  decision log; subscription-CLI workers with a scrubbed environment and a paid-wrapper guard; a deliberately paid
  CLI lane with its own budget; provider usage-meter floors; accounts can be `disabled`.
- Account pools with least-recently-used rotation and cooldown backoff on rate or quota limits; lanes that run on
  another host over ssh (own login per machine, task in a private temp dir, secrets scrubbed remotely).
- `taskrail-onboard`: one screen with every lane's account, limits and next step; guided private-window login.
- Ledgers: one cross-process locking protocol (`ledgerio`); torn or malformed records are preserved and flagged,
  paid calls are blocked while a ledger is unreliable, `accept` records a reviewed haircut in an audit file.
  Evaluation and prototype of SQLite accounting (`docs/research/LEDGER_SQLITE.md`, not wired in).
- Tests no longer assume any machine-specific path; CI runs on Linux, Windows and macOS.
- `scripts/release_check.py`: builds sdist and wheel, installs into fresh virtualenvs, verifies zero dependencies, entry points, a smoke flow, credential isolation and budget enforcement on the installed product.
- `bench/`: reproducible harness comparing a native agent run with the same agent inside a rail (tokens, cache-read tokens, cost, latency, success), with task fixtures proven unsolved-as-shipped and solvable. Ships no results.
- The example router config is now packaged (`taskrail/data/router.example.json`) so an installed copy can onboard; README rewritten.

## 0.1.0

First public version.

- `taskrail` CLI: task specs, context manifests, budgets (tokens, minutes, no-progress), controlled
  worker runs, proof packets with executable acceptance checks, review, approve/reject/revise, and
  merge/publish/submit gates. Queue planning and policy-gated dispatch with receipts and exports.
- Token budgets are enforced: `taskrail run` passes the remaining budget (`TASKRAIL_MAX_TOKENS`)
  and a usage file (`TASKRAIL_USAGE_FILE`) to the worker and refuses further runs once spent.
- `taskrail-mcp`: stdio MCP server. Approve, reject and revise are not exposed.
- `taskrail-router`: tool-using OpenAI worker with a path-confined file toolset, a command
  denylist, per-account limits and a reserve-then-settle spend ledger. Configured in
  `~/.taskrail/router.json`.
- `taskrail-usage-wrap`: token reporting and caps for Codex and Claude Code CLI workers.
- `evals/log_meter/`: measure prompt-cache re-reads and context growth in Claude Code and Codex logs.
