# One task with TaskRail, start to finish (for agents)

A user asked you to do a task with TaskRail, with a budget and a check. This page is enough; you need no provider setup, no
router and no `taskrail authorize` (that is only for the MCP server). Python 3.10+, no other dependencies.

**1. Install, outside the project.** Use the address the user gave you. If this fails, say so and stop: do not do the work
without TaskRail unless the user agrees.
```bash
git clone --depth 1 https://github.com/dodge1218/taskrail-cli ~/taskrail
python3 -m venv ~/taskrail/.venv && ~/taskrail/.venv/bin/pip install -q ~/taskrail    # Windows: .venv\Scripts
export PATH="$HOME/taskrail/.venv/bin:$PATH"
```

**2. Create the task, in the project folder.** Take the check and the limits from the user, one `--check-command` for each check.
If the user gave no check, write one that prints every problem it finds, and say that it is yours.
```bash
taskrail init
taskrail new "GOAL" --check-command "CHECK" --deliverable FILE --max-tokens N --max-minutes M
taskrail context --repo .
```

**3. Start a worker, then let TaskRail check.**
```bash
taskrail run --adapter shell --command 'WORKER'   # single quotes: a worker command may contain double quotes
taskrail proof --check-acceptance --strict      # exit 0 only when every check passed
```
What to use as WORKER:
- **A small edit you can already write:** a script that makes it, for example `python3 /tmp/edit.py`. This is the cheapest. No
  second model works. TaskRail says "not reported" for its tokens; that is no failure, do not run it again for that.
- **More work:** a second session of the agent program you are. TaskRail stops it at the time limit and counts its tokens. Write
  the user's whole requirement, the files and the rules to `BRIEF.md` in the project first; the worker does not see your chat.
  The user's token budget covers this; without a budget, ask first. WORKER is one of these lines:
  ```text
  taskrail-usage-wrap --format claude -- claude -p --output-format stream-json --verbose --permission-mode acceptEdits "Read BRIEF.md and do exactly what it says. You are the worker: do not use TaskRail."
  taskrail-usage-wrap --format codex -- codex exec --json --sandbox workspace-write "Read BRIEF.md and do exactly what it says. You are the worker: do not use TaskRail."
  ```
- Ask the user before you use another program, account or paid service.

**4. If the proof says `inconclusive`,** a check could not run: correct its command or report "not verified"; the work is not the
problem. **If it says `failed`,** its text lists every failed check with what it printed. Correct all of it in one go, and the same kind
of problem in similar places; then repeat step 3 on the same task. Do not change a check, and do not open one that the user
called private. Stop when the budget or the user's limit on attempts is used up.

**5. Tell the user,** in this order:
1. One word: **passed**, **failed**, **partly done**, **not verified**, **over budget** or **refused**.
2. What changed, and what the check does and does not cover. TaskRail verified that check, nothing more.
3. What failed on the way.
4. Tokens: the worker's, from the proof (`taskrail status` repeats them). Your own conversation is **not** counted by TaskRail, and
   the budget does not stop it. Say that; do not say that the whole job stayed within the budget.
5. That `.taskrail/` in the project holds the record, and that approval is open. Approving is for a person, not for you.
