# What TaskRail protects, and what it does not

TaskRail limits what an agent may start, checks the result itself, and keeps a record. It is not a sandbox, not antivirus, and not a guarantee that nothing goes wrong.
This page lists real ways agent work fails, what TaskRail does about each, and what is still open.

- It describes the code in this repository. The latest release may lack some of it; see the [CHANGELOG](CHANGELOG.md).
- For everyday failures (full disk, no memory, a worker waiting all night) read [What your agents might be doing while you're asleep](docs/WHILE_YOU_SLEEP.md).
- To report a vulnerability, follow [SECURITY.md](SECURITY.md). Please do not open a public issue.

## Who enforces what

| Layer | What it enforces | What it does not do |
|---|---|---|
| **TaskRail** | Its own workflow: what it starts, with which limits, which checks run, what counts as verified, which approval passes a gate | It cannot stop a program that goes around it. It does not limit which files or addresses an ordinary worker can reach |
| **OpenShell** (optional) | The sandbox policy: which files a worker can read and write, which addresses it can reach | It does not judge the work. It covers only tasks you mark with `--isolation openshell`, or all new ones with `taskrail isolate --always` |
| **Zen** (optional) | Nothing by default: it reports free memory and CPU cores. With `TASKRAIL_ZEN=enforce`, a local worker waits until there is room | It is not a sandbox. It does not cap a worker that is already running, and does not guard your disk |
| **Operating system** | User accounts: what one account can read, write and stop | Two programs of the same account are not protected from each other. By default, your worker runs as you |
| **The model's goodwill** | Nothing. "Do not touch that folder" in a prompt is a request | It often works. It is not a limit |

When you read "TaskRail refuses" below, ask: could the worker do it without asking TaskRail? If it runs as your user, often yes.

## The table

All evidence is in [`tests/`](tests/). To run one: `python -m unittest tests.test_verification -k test_missing_deliverable_fails`.
Many tests use small stand-in programs instead of a real model, OpenClaw or OpenShell. Some run only on Linux or only with Zen installed; see [Where this was tested](#where-this-was-tested).

"Default" means that a normal task needs no extra setting.

### Is the work really done?

| What can go wrong | What TaskRail does | Required configuration | Remaining limitation | Evidence |
|---|---|---|---|---|
| An agent says "done" and it is not | Runs your checks itself. A check that failed, did not run or is missing never gives "verified" | At least one mandatory check (`--check-command`) | A weak check passes weak work | `test_verification.py::test_status_is_never_verified_without_passing_mandatory_evidence`, `::test_no_mandatory_check_is_inconclusive_never_verified` |
| A promised file was never made | Fails the verification | `--deliverable FILE` | Says that the file exists, not that it is good | `test_verification.py::test_missing_deliverable_fails` |
| The test command ends well but ran no tests | Fails it, or calls it inconclusive | The `tests` profile instead of a plain command | It counts tests; it does not judge them | `test_verification.py::test_tests_profile_rejects_exit_zero_with_zero_tests` |
| The checks are made easier after the work began | Freezes the checks at the start. An edited task is not started and not verified | Default | A program with your rights can replace the frozen copy too, unless `TASKRAIL_SEAL_DIR` is out of its reach | `test_verification.py::test_editing_the_checks_after_freezing_is_detected`, `test_publication_gate.py::test_an_edited_success_definition_is_not_dispatched` |
| Someone edits the stored result to "verified" | Notices a changed record. With a key, only signed records count | Default for simple edits; `TASKRAIL_SEAL_KEY_FILE` against forgery | Without a key, a careful forger with your rights can write a matching record | `test_verification.py::test_tampered_verification_record_is_detected`, `::test_signed_records_reject_forgery_when_a_key_is_configured` |

### Who may approve?

| What can go wrong | What TaskRail does | Required configuration | Remaining limitation | Evidence |
|---|---|---|---|---|
| A worker approves its own work | Offers agents no approve tool, and refuses `approve` inside anything it started | Default | The refusal is a guard: a worker running as you can remove the mark it relies on. The next row shows what a key adds | `test_trust_boundary.py::test_mcp_client_cannot_approve_its_own_work_through_taskrail_run` |
| A worker removes that mark and forges an approval | `gate publish` and `gate submit` accept only a signed approval | `TASKRAIL_SEAL_KEY_FILE`, readable by you and not by the worker | `gate merge` accepts unsigned approvals when no key is set, and says so. If the worker can read the key, signing proves nothing | `test_trust_boundary.py::test_worker_that_clears_the_marker_still_cannot_satisfy_a_key_holders_gate`, `test_publication_gate.py::test_no_key_wrong_key_and_forged_approvals_are_refused` |
| The approval record is missing or belongs to nothing | Blocks the gate | Default | A gate answers yes or no. It cannot stop someone who publishes without asking it | `test_trust_boundary.py::test_forged_proof_pointing_at_a_missing_task_is_blocked`, `test_publication_gate.py::test_an_old_state_without_an_approval_record_is_refused_not_a_crash` |
| A file changes after you approved it | Compares contents. A changed file makes the approval stale | Default; `gate publish` needs `--deliverable` | Files are compared when the gate is asked, not afterwards. Without declared files, folders such as `node_modules` are not covered | `test_trust_boundary.py::test_edit_after_approval_is_caught_when_no_deliverable_was_declared`, `test_publication_gate.py::test_a_missing_or_changed_file_is_refused` |

### What may an agent start?

| What can go wrong | What TaskRail does | Required configuration | Remaining limitation | Evidence |
|---|---|---|---|---|
| An agent asks TaskRail to run some other command | Starts only the exact workers and checks a person allowed | Work that comes through MCP (OpenClaw, Claude Code, Codex); `taskrail authorize` or `setup-openclaw` | What you type in your own terminal needs no permission. An agent with its own shell can run commands without TaskRail | `test_authorization.py::test_other_commands_are_refused_on_every_mcp_path` |
| The text is the same but the script behind it changed | Refuses until you allow it again | As above | Files that a script loads, and programs found through `PATH`, are not compared | `test_authorization.py::test_an_approved_exact_command_and_its_near_misses` |
| An agent gives itself permission | Refuses; a person must answer | As above | A program running as you can edit the permission file | `test_authorization.py::test_an_agent_cannot_grant_itself_and_a_person_can`, `test_consent.py::test_neither_mcp_nor_the_worker_can_say_yes` |
| You withdraw permission while a worker waits for free memory | Checks again when its turn comes, and does not start it | As above, with `TASKRAIL_ZEN=enforce` | A worker that already runs is not stopped | `test_authorization.py::test_revoked_while_waiting`, `::test_expired_while_waiting` |
| The same task is started twice | Refuses the second start | Default | It protects the task, not the outside world: work done outside TaskRail can still be repeated | `test_publication_gate.py::test_a_running_task_is_not_started_twice` |
| A crash hides whether a step (a deploy, say) happened, and it is repeated | Stops and asks instead of repeating | Router with `--guarded`, step marked as a write | "Exactly once" is not possible. A person must look | `test_state_hardening.py::test_interrupted_write_is_indeterminate_not_silently_repeated` |

### What does it cost?

| What can go wrong | What TaskRail does | Required configuration | Remaining limitation | Evidence |
|---|---|---|---|---|
| Several workers spend the same money at once | Reserves before each call, one at a time | `taskrail-router` with an API key and a cap | Input size is estimated, so one call can cost a little more than reserved | `test_atomic_reservation.py::test_concurrent_processes_cannot_exceed_the_cap`, `test_dollar_budget.py::test_two_workers_share_the_limit` |
| A budget is used up | Refuses the next start. Stops a running Claude worker after the call that passed the limit | `--max-tokens` (250,000 by default), `--max-usd`, and a worker that reports its use | **A running worker can overshoot.** Codex and OpenClaw report only at the end of a turn, so that turn is not cut short | `test_dollar_budget.py::test_four_allowed_five_needed`, `::test_codex_is_noticed_only_at_the_end` |
| A worker does not say what it used | Shows "not reported" or "at least N", never 0. With a dollar limit, the rest counts as used | Default; `taskrail-usage-wrap` makes common CLIs report | **What is not reported cannot be counted**, and does not use up `--max-tokens` | `test_trust_boundary.py::test_a_worker_that_reports_nothing_is_recorded_as_uncounted`, `test_dollar_budget.py::test_no_report_uses_up_the_dollar_limit` |
| A worker reports nonsense, such as a negative number | Rejects the report | Default | A believable number that is too low is not noticed | `test_trust_boundary.py::test_reports_that_cannot_be_true_are_rejected` |

### What happens when something breaks?

| What can go wrong | What TaskRail does | Required configuration | Remaining limitation | Evidence |
|---|---|---|---|---|
| A worker hangs, or leaves programs running | Stops it and what it started, at the time limit and when it ends | `--max-minutes` (45 by default) | Not covered: programs started through another service (Docker, a scheduler). On macOS a detached program can survive | `test_trust_boundary.py::test_cli_run_kills_a_detached_worker_child_at_the_limit`, `::test_process_left_behind_on_normal_exit_is_stopped_and_reported` |
| TaskRail itself is killed | Marks the task as interrupted. Does not start a second worker next to the first | Default | **The worker can go on.** See [Limits](#limits), point 2 | `test_recovery.py::test_killed_runner_is_detected_recorded_and_the_task_can_be_run_again` |
| A worker on another machine goes on after the limit or a lost connection | The other machine stops it | An SSH lane of the router | Tested with a stand-in for SSH. A program that detaches itself on purpose may escape | `test_pools_remote.py::test_a_time_limit_also_stops_the_command_on_the_host`, `::test_the_host_stops_by_itself_when_the_connection_is_lost_silently` |
| Two tasks overwrite each other's files | The second works in a private copy, or has to wait. Only its declared files come back | `--deliverable` on both tasks | The copy is not a sandbox: a worker that uses full paths can still write into the project | `test_parallel_tasks.py::test_a_second_worker_cannot_overwrite_the_file_of_a_running_one`, `::test_a_target_that_changed_meanwhile_is_a_conflict` |

### What can leak?

| What can go wrong | What TaskRail does | Required configuration | Remaining limitation | Evidence |
|---|---|---|---|---|
| A report you share contains keys, names or paths | Replaces known kinds of secrets, home folders, user names, e-mail and IP addresses | `taskrail export` without `--raw` | It goes by pattern: read the copy before you share it. The private originals in `.taskrail/` are not redacted | `test_export_privacy.py::test_task_bundle`, `::test_raw_is_explicit_and_warns` |
| A worker gets the key that signs approvals | Never passes it on | Default | A worker running as you may still read the key file | `test_trust_boundary.py::test_worker_launched_by_run_gets_no_signing_material` |
| A worker gets your API keys | Removes them from commands a model chose in the router. For other workers and checks, only if you ask | Default in the router; otherwise `TASKRAIL_SCRUB_ENV=1` | Without that setting workers get your environment. Key files on disk stay readable | `test_input_hardening.py::test_key_is_not_visible_whatever_the_variable_is_called`, `test_trust_boundary.py::test_child_env_removes_signing_material_for_every_role_and_spelling` |
| A worker touches files or addresses it does not need | Starts it only in the OpenShell sandbox you confirmed, or not at all. Takes back only declared files | Linux, Docker, OpenShell, OpenClaw; `taskrail isolate`, then `--isolation openshell` | The policy is yours to write. **An allowed request can still carry data out** | `test_isolation.py::test_the_work_is_done_inside_and_only_declared_files_come_back`, `::test_nothing_starts_when_the_sandbox_is_not_certain` |
| The record of the sandbox is missing or altered | Does not verify the work | As above | Someone with your rights who rewrites every record consistently is not noticed | `test_isolation.py::test_an_altered_record_log_or_file_is_not_verified` |

For the sandbox there are also 16 recorded runs with real workers: the same task with and without OpenShell, [with results and limits](examples/openshell_assessment/README.md).
`test_openshell_evidence.py::test_the_recorded_runs_fit` checks that these records agree with each other. They are records, not proof against someone who invents them.

## Limits

1. **Same user, same rights.** Programs running as you can change TaskRail's records, permissions and settings. For real separation, run the worker as another user or in a sandbox, and keep the
   key where it cannot read it ([how](docs/TRUST_BOUNDARY.md#recommended-protected-deployment-one-machine-two-os-identities)).
2. **A killed TaskRail can leave a worker running.** What happens next depends on the worker. A sandbox or an OpenClaw session is ended at the next run or check of that task. An ordinary local worker is
   *not* stopped: TaskRail names its process number and refuses to start the task until it has ended. Until you look, nobody stops it.
3. **Budgets stop new starts.** A worker that is running may overshoot. For a hard limit, also set a spending limit at your provider.
4. **Usage that is not reported cannot be counted.** Totals then say "at least".
5. **Checks run on your machine, outside any sandbox.** This also holds for `--isolation openshell`. A check such as `pytest` can execute code the worker delivered, with your rights. Read the files first, or use checks that only read.
6. **An allowed network request can still carry data.** Reading one web page can send something in its address. A sandbox also does not stop what the worker sends to its model provider.
7. **Worker isolation needs Linux, Docker, OpenShell and OpenClaw.** Without all four, workers run with the rights of your account. TaskRail then refuses a task that demands isolation; it does not fall back.
8. **Outside actions cannot be undone.** TaskRail cannot take back an e-mail, a payment or a push made by a worker that had the means.
9. **Work done without TaskRail is not covered.** An agent with its own shell can simply not use it. Only `verified` in `taskrail status` means that your checks ran and passed.
10. **"Verified" means that your checks passed.** It does not mean correct, complete or secure.

## Where this was tested

- The tests are written for Windows and Linux. We make no claim for macOS here; process cleanup is known to be weaker there.
- Isolation: real runs on Linux with OpenClaw 2026.12.16 and OpenShell 0.1.12. The automatic tests use stand-ins for both.
- Zen: the tests with a real Zen are skipped unless you install it (`TASKRAIL_TEST_ZEN_DIR`). The permission tests above use a stand-in for its queue.

More detail: [Trust boundary](docs/TRUST_BOUNDARY.md) · [Isolated workers](docs/OPENSHELL.md) · [Permissions in OpenClaw](docs/OPENCLAW.md#permissions-what-taskrail-enforces) · [Token and dollar limits](docs/WORKER_USAGE.md)
