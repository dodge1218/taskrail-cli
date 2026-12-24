# What your agents might be doing while you're asleep

These are ordinary failures. No attacker is needed, only an agent that keeps going, or one that stops too early.
For each: what happens, what TaskRail does about it, and what helps even if you never install TaskRail.

| Failure | TaskRail |
|---|---|
| [Filling the disk](#filling-the-disk) | **Not solved** |
| [Using up memory and swap](#using-up-memory-and-swap) | Partly, with Zen |
| [Starting too many workers](#starting-too-many-workers) | Partly |
| [Trying the same thing again and again](#trying-the-same-thing-again-and-again) | Partly |
| [Using up a whole subscription window](#using-up-a-whole-subscription-window) | Partly |
| [Reading the same text over and over](#reading-the-same-text-over-and-over) | Partly, only in the router |
| [Paying a strong model for a mechanical check](#paying-a-strong-model-for-a-mechanical-check) | Yes |
| [Stopping to ask, and waiting all night](#stopping-to-ask-and-waiting-all-night) | Yes, for what TaskRail starts |
| [Saying "done" too early](#saying-done-too-early) | Yes, as far as your check goes |
| [Downloading things that do not belong on your computer](#downloading-things-that-do-not-belong-on-your-computer) | **Not solved** by default; partly with OpenShell |
| [Leaving programs running](#leaving-programs-running) | Mostly |

Test names refer to files in [`tests/`](../tests/). The full list of protections and limits is in [PROTECTIONS.md](../PROTECTIONS.md).

## Filling the disk

An agent clones whole repositories, downloads models or data sets, and keeps every build. By morning the disk is full and other programs fail too.

**TaskRail: not solved.** It does not watch free space, limit downloads or clean up. The time limit ends a worker, but a fast connection can fill a disk well within 45 minutes. In an OpenShell sandbox the files
are deleted with the sandbox afterwards, but until then they take up space on the same machine.

**Without TaskRail:** give agents their own partition, virtual disk or quota, so that only that fills up. Set an alarm for low space. Ask for `git clone --depth 1`, or for single files. Say in the task how much may be downloaded.

## Using up memory and swap

Several workers, each with its own tools and test runs, need more memory than there is. The computer starts to swap and hardly reacts.

**TaskRail: partly, with the optional tool [Zen](https://github.com/dodge1218/zen).** By default Zen only reports. With `TASKRAIL_ZEN=enforce` a local worker waits until Zen finds enough free memory and CPU cores, and if that takes
too long it does not start. This is an estimate made before the start (1024 MiB and one core, unless you set `TASKRAIL_ZEN_MIB` and `TASKRAIL_ZEN_CORES`). A worker that grows later is not stopped.
Evidence: `test_zen_integration.py::test_8_enforced_dispatch_respects_both_limits`, which needs a real Zen and is skipped without one.

**Without TaskRail:** let the operating system set the limit. On Linux: `systemd-run --user --scope -p MemoryMax=4G -p MemorySwapMax=0 your-command`. In Docker: `--memory 4g`. Start with one worker and measure it before you start five.

## Starting too many workers

You started one agent. It started helpers, and they started theirs.

**TaskRail: partly.** A task that is running is not started a second time (`test_publication_gate.py::test_a_running_task_is_not_started_twice`). Two tasks that would write the same file take turns
(`test_parallel_tasks.py::test_a_second_worker_cannot_overwrite_the_file_of_a_running_one`). `taskrail capacity` suggests how many workers fit your token budget and, with Zen, your machine.
**Not solved:** there is no overall maximum number of workers, and TaskRail does not count the helpers a worker starts inside its own program.

**Without TaskRail:** set the limit for helpers in the agent's own settings, if it has one. In a container, `--pids-limit` caps the number of processes. Look at the process list before you go to bed, not only at your terminal windows.

## Trying the same thing again and again

A command fails. The agent runs it again, unchanged, a hundred times.

**TaskRail: partly.** When a check fails, the one-call tool `taskrail_do` sends the reason to the approved worker agent and lets it correct its work once. You can allow 0 to 3 corrections
(`test_do_task.py::test_corrections_can_be_switched_off_and_have_an_end`), and a used-up budget ends them earlier (`::test_a_used_up_budget_ends_the_corrections`).
In the router's guarded mode (`--guarded`) a plan that failed is not run again until something has changed (`test_guarded.py::test_no_automatic_retry_of_an_identical_failed_plan`).
**Not solved:** what a worker repeats inside its own turn. Only the time limit, and the budget where use is reported during the run, end that.

**Without TaskRail:** write the end into the task: "after two failed attempts, stop and write down what you saw." Put `timeout 20m` in front of the command. Use a real limit as well, because an instruction is only a request.

## Using up a whole subscription window

One long job at night uses what was meant for the whole week.

**TaskRail: partly.** Every task has a token limit, 250,000 unless you change it, and the next start is refused when it is used up (`test_openclaw_worker_usage.py::test_the_task_budget_and_status_see_the_worker`).
The limits are per task, so many tasks together can still empty a window. A running worker can go over, and a worker that reports nothing is not counted.
In the router you can turn on economic routing (`"economic_routing": true`). It leaves out a subscription that is known to be used up and does not switch to paid use silently
(`test_resources.py::test_subscription_exhaustion_excludes_the_lane_and_nothing_falls_to_metered`). Codex records how much of the window is used. Claude Code's local records do not, so there you must enter it yourself.

**Without TaskRail:** run the first job of a new kind while you are awake, and look at the usage page before and after. For API keys, set a spending limit at the provider: it is the only limit that no local program can get around.

## Reading the same text over and over

An agent looks for one line in a long build log, and the whole log is sent again with every following step. Repeated text is often billed at a lower cache price, but it is not free.

**TaskRail: partly, and only for workers of its own router.** With `--evidence-refs`, a large tool output that was already shown is replaced by a short reference
(`test_guarded.py::test_evidence_refs_send_identical_large_output_once`). `--mode bounded` gives each step only a small part of the history. That saved tokens in our tests, but fewer tasks passed; [see the numbers](COSTS.md) before you use it.
**Not solved:** TaskRail does not control what Claude Code, Codex or OpenClaw keep in their own context.

**Without TaskRail:** let commands write to a file and show only the end: `make > build.log 2>&1; tail -n 30 build.log`. Start a new session for a new job. Keep standing instructions short.

## Paying a strong model for a mechanical check

"Do the tests pass?" does not need a model. Neither does "does the file exist?" or "do the totals agree?"

**TaskRail: yes.** Checks are programs that TaskRail runs itself; the check uses no model tokens unless you write one that calls a model. There are built-in checks for common cases, such as recomputing a number from the raw data
(`test_verification.py::test_numeric_recompute_catches_summary_that_disagrees_with_raw_data_and_incomplete_rows`).
The router can also try a cheap model first and use a stronger one once, only if the check fails (`test_routine_escalation.py::test_fail_then_escalate_once`).
This does not make every job cheaper: the work around a check costs tokens too ([measured](COSTS.md)).

**Without TaskRail:** ask the agent to write a script that decides, then run the script yourself. Do that for everything you check more than twice.

## Stopping to ask, and waiting all night

You expect a finished job. The agent worked for five minutes, asked a routine question, and waited until morning.

**TaskRail: yes, for what TaskRail starts.** You allow a worker, its checks and the limits once, for one task or for a number of days. Within that, it starts without asking again
(`test_authorization.py::test_the_approved_worker_runs_repeatedly_without_a_question_and_is_verified`, `test_consent.py::test_for_days_covers_later_tasks_within_the_same_limits`).
Anything outside is refused, and the agent can go on with the rest.
**Not solved:** questions from other programs. OpenClaw, Claude Code and Codex have their own permission settings, and a prompt there still waits for you.

**Without TaskRail:** do a short trial run of the same job and note every question. Allow exactly those things in the agent's settings. Tell it what to do when something is not allowed: skip it, write it down, go on. Do not switch
off all permission questions to get a quiet night, unless the agent runs somewhere it can do no harm.

## Saying "done" too early

The summary sounds sure. The file is missing, or the tests never ran.

**TaskRail: yes, as far as your check goes.** The worker's own statement does not count. Work without a passing check is not called verified
(`test_verification.py::test_status_is_never_verified_without_passing_mandatory_evidence`), and a test command that ran no tests does not pass the `tests` profile
(`::test_tests_profile_rejects_exit_zero_with_zero_tests`).
**Not solved:** a check that asks the wrong question. In our own comparison some work passed its visible check and failed a hidden one ([numbers](COSTS.md)).

**Without TaskRail:** decide before the start how you will recognise success, and write it as a command. Run it yourself, in a fresh terminal. Ask for evidence, not for a summary.

## Downloading things that do not belong on your computer

You ask for background reading on a security topic. The agent downloads whole repositories, test samples included, and your antivirus raises the alarm. Such an alarm does not have to mean an attack, but you will have to find that out.

**TaskRail: not solved by default.** An ordinary worker can download whatever your account can. TaskRail does not scan files and does not know which ones are dangerous.
**Partly, with OpenShell** (Linux, Docker, OpenShell and OpenClaw needed): the worker reaches only the addresses in your policy, its files stay in the sandbox, only the declared files come back, and the sandbox is deleted
(`test_isolation.py::test_the_work_is_done_inside_and_only_declared_files_come_back`). Declare a report, not a folder of downloads. A declared file can still be harmful, and your checks run outside the sandbox.

**Without TaskRail:** do such research in a virtual machine or on a separate computer, without your accounts and keys. Say in the task: "Read online, clone nothing, bring back only a report with links."
If an alarm does go off, stop the agent and write down what was found and where, before anything is deleted. Do not add exceptions to the antivirus just to silence it.

## Leaving programs running

The task is over. Its web server, file watcher or test browser is not.

**TaskRail: mostly.** When a worker ends or reaches its time limit, TaskRail stops what it started (`test_trust_boundary.py::test_process_left_behind_on_normal_exit_is_stopped_and_reported`,
`::test_cli_run_kills_a_detached_worker_child_at_the_limit`). After a run of the approved OpenClaw agent it closes that agent's session before it checks the work (`test_authorization.py::test_the_session_is_closed_after_every_run`).
**Not solved:** programs started through another service, such as Docker or a scheduler. On macOS a detached program can survive. If TaskRail itself is killed, an ordinary worker can go on; TaskRail names it at the next start of
that task and starts nothing next to it, but does not stop it (`test_recovery.py::test_killed_runner_is_detected_recorded_and_the_task_can_be_run_again`).

**Without TaskRail:** run each job in something you can end as a whole: a container, a virtual machine, or `systemd-run --user --scope`. In the morning, check `docker ps`, the process list and your scheduled jobs.

## Before you go to bed

1. Is there a command that decides whether the work is good?
2. Is there a time limit, and a spending limit **at the provider**?
3. Can the agent fill the disk you work on, or only its own?
4. Can it reach accounts, keys or people it does not need tonight?
5. What should it do when something is not allowed? If the answer is "wait", it will wait.
6. Will the computer stay awake?
