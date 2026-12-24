---
name: taskrail
description: TaskRail lowers the cost of getting AI agent work done. Use when someone asks what TaskRail is, how to install, configure or run it, how to run a task on a cheaper bounded worker, verify results with scripts instead of AI review, recover from a failure, or turn a feature off.
---

# TaskRail

TaskRail is a local, standard-library Python toolkit. It runs agent tasks in small, fresh worker sessions (bounded
context), routes each task to an authorized model, accepts results with deterministic checks, and records the cost of
every call. Its goal is the lowest spend per verified result. It is not a goal to maximize TaskRail usage.

## Check what is installed (always first)
- `taskrail help`: the installed version, commands and capabilities. Trust it over this file.
- If neither the command nor `taskrail_*` tools exist, TaskRail is not installed; `reference/install.md` has the steps.
  - The user named an address or folder to use TaskRail from: that is the request to install it. Do so, outside the project.
  - Otherwise say so first and stop. Do the work without TaskRail only if the user agrees.

## Common jobs
| The user wants to | Do |
|---|---|
| install or configure | `reference/install.md` |
| run one task cheaply | `taskrail-router --task TASK.md --root REPO --mode bounded` (details: `reference/run.md`) |
| check a result without paying for review | `reference/verify.md` |
| know where money goes, before changing anything | the `taskrail-optimize` skill, or `taskrail optimize` |
| look back at past usage (7, 30, 365 days) | `taskrail-audit --period 30d` (read-only; consumption, not savings) |
| check that a test really proves the fix | verification profile `discriminating` (`reference/verify.md`) |
| how many workers fit right now | `taskrail capacity --workers N` (uses Zen when installed) |
| see savings | the `taskrail-stats` skill, or `taskrail stats` |
| share savings (optional) | the `taskrail-report` skill |
| fix a failure, or turn something off | `reference/recover.md` |

## Give a task to a worker (budget, check, proof)
Use this when the user asks for work to be done through TaskRail. It needs no router and no provider setup.
1. If `taskrail_*` MCP tools are present, use them: `taskrail_do` does all steps of the table in one call. Otherwise use the same commands in a shell.

   | step | MCP tool | shell |
   |---|---|---|
   | once per project | `taskrail_init` | `taskrail init` |
   | create | `taskrail_new` | `taskrail new "GOAL" --check-command "CHECK" --deliverable FILE --max-tokens N --max-minutes M` (the user names an amount, "under $4": `max_usd: 4` / `--max-usd 4`; no token number from the user: leave `max_tokens` out, do not guess one) |
   | context | `taskrail_context` | `taskrail context --repo .` |
   | start the worker | `taskrail_run` with `dry: false`, `adapter: "shell"` | `taskrail run --adapter shell --command "WORKER"` |
   | verify | `taskrail_proof` | `taskrail proof --check-acceptance --strict` |

2. Start only a worker the user approved.
   - Over MCP: an approved command goes into `command`, exactly as approved, without `instructions`; `instructions` is only
     for an approved worker agent.
   - In a shell, `taskrail authorize` is not needed. A request to do this task through TaskRail with a token budget covers an
     edit script you write and, up to that budget, a second session of the agent program you are, with the same login.
     Ask first for any other program, account or paid service, and before changing files outside the project.
   - If the worker reads a file such as `BRIEF.md`, write the whole requirement there, in the project folder, before every
     start, and that the worker does the work itself and does not use TaskRail.
3. If TaskRail refuses, read why. An approved command under the wrong argument: call it correctly. Permission missing: over
   MCP call `taskrail_permission` once; it makes one numbered list, and the user may answer "all except 4". Show the list
   unchanged, record a no from the chat with `request` and `refuse`, go on with the allowed items and report what was left out.
   A yes counts only from the user's own prompt or terminal. Never run `taskrail authorize` yourself. Budget used up or an approved file
   changed: stop and report. Do not do the work without TaskRail unless the user agrees.
4. If the proof fails, give the worker every reason it lists, at once, run it again on the same task, then make the proof again,
   while the budget and the user's limit on attempts allow it. Never change the check. If you write a check, let it print every
   problem it finds, not only the first. Only a proof that passed is "verified".
5. Begin the report with one word for the outcome: passed, failed, partly done, not verified, over budget or refused. Then what
   the check covers, what failed on the way, and the worker's tokens. A run that reported none has an unknown cost, and your own
   conversation is never counted: do not say that the whole job stayed within the token budget.

## Rules
- Do not change configuration, spend money, or send data anywhere without the user's explicit approval.
- Never read, print or copy API keys or login files.
- Report measured numbers with their labels (measured, modeled, estimated). Do not promise savings for a workflow
  that has not been measured.
- Keep cache reuse that pays for itself: start fresh sessions at natural phase boundaries, not on every call.
