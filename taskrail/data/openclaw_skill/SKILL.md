---
name: taskrail
description: Run work as bounded TaskRail tasks with a budget, an independent acceptance check and a proof packet, via the taskrail MCP tools.
---
# TaskRail

Use it when the user asks for work that should be bounded, checked or reported, or gives a budget.

**Call `taskrail__taskrail_do` once** (exact id behind the tool search: `mcp:taskrail:taskrail__taskrail_do`). It creates the task, asks for permission, starts the approved worker, runs the check,
sends a failure back to the worker once, and returns the verdict, tokens and cost.
Make it your first step: the worker reads the files, so do not read them yourself, and write no plan and no progress card.
- `goal` (text): the user's whole requirement in their words. The worker sees only this.
- `check_command` (list): each item one complete command line, exactly as given. No check from the user: write a small one and say you did.
- `deliverable` (list): paths of the files to produce or change, no descriptions; leave out what you do not know.
- Limits only if the user named them: `max_tokens`, `max_usd` ("under $4": 4), `max_minutes`. Never make up a token number
  (default 250,000; one agent turn alone often counts 30,000 to 120,000).
- `corrections: 0` if the user wants one attempt only; a number you name holds for the whole task.
- `ask_first: true` if the user wants to see the permissions first. `uses`: outside services the work needs.

**If it returns a numbered list**, nothing has started. Show the list unchanged with its `taskrail authorize --request ...` line
and end your turn. Do not ask with another tool. After the answer: `taskrail_do` with only `task_id`.
- A no you hear in the chat ("everything except 4"): first `taskrail__taskrail_permission` with `request` and `refuse: [4]`.
- A yes to a worker or check counts only from the user's own prompt or terminal. You cannot pass it on.
- Leave refused items out, do not work around them, name them in your report. `CANNOT BE BLOCKED`: respecting a no is up to you.

**If the check still fails**, call it again with `task_id` and `instructions` (what is still wrong), while budget is left and the
user did not limit the attempts. Never change the check.

Report TaskRail's verdict and numbers, not your impression: what was done, who wrote the check, that nothing beyond the check was
verified, what failed on the way, worker tokens and cost (unknown stays unknown; your own chat is not in them). Say it is done
only if TaskRail says `verified`. The time limit is hard; the token and dollar limits can be passed by a running worker, then
nothing new starts. Approval before merging or publishing is a human step.

If the `taskrail__` tools are missing, say so first and never call the result verified by TaskRail. The project is on the TaskRail
server's machine; your own shell may be in a sandbox that cannot see it, so do not look there and do not start the worker yourself.
