<picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg"><img src="docs/assets/logo-light.svg" alt="TaskRail" height="64"></picture>

**Give your AI agents a budget, boundaries and a way to prove they finished.**

<p>
<a href="https://github.com/dodge1218/taskrail-cli/releases"><img src="https://img.shields.io/github/v/release/dodge1218/taskrail-cli?include_prereleases&amp;sort=semver&amp;label=release&amp;color=blue" alt="Latest release"></a>
<a href="https://github.com/dodge1218/taskrail-cli/actions/workflows/test.yml"><img src="https://img.shields.io/github/actions/workflow/status/dodge1218/taskrail-cli/test.yml?branch=main&amp;label=tests" alt="Tests on main"></a>
<a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10 or newer"></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
<a href="CHANGELOG.md"><img src="https://img.shields.io/badge/maturity-alpha-orange" alt="Maturity: alpha"></a>
<a href="integrations/openclaw/README.md"><img src="https://img.shields.io/badge/OpenClaw-integrated-blue" alt="OpenClaw: integrated" title="Integration made by this project, not an endorsement by OpenClaw"></a>
<a href="docs/OPENSHELL.md"><img src="https://img.shields.io/badge/NVIDIA%20OpenShell-integrated-blue" alt="NVIDIA OpenShell: integrated" title="Integration made by this project, not a certification or endorsement by NVIDIA"></a>
</p>

You hand over a job and walk away. Your agent asks for permission once, up front. TaskRail stops the worker at a time limit, starts nothing more after a token limit, and runs the final check itself. "Done" is TaskRail's verdict, not the agent's word.

It works next to Claude Code, Codex, OpenClaw or any agent you can start from a terminal. TaskRail itself needs Python 3.10+, no other packages and no account; your agents may need a paid model. MIT, alpha.

[Quickstart](#start) · [Savings](#how-much-can-taskrail-save-you) · [OpenShell demo](examples/openshell_assessment/README.md) · [Protections](PROTECTIONS.md) · [Handbook](docs/HANDBOOK.md)

## What it looks like

A real run in OpenClaw, recorded on 23 December 2026, shortened at `...`. A tester typed the answers; the project is a small example.

> **You:** Use TaskRail for this project and have the worker do it in the sandbox (OpenShell). The job: run the project's self test ... and write summary.json for the team ... Budget 200000 tokens and 10 minutes.

TaskRail answers with one numbered list, before anything starts. Here only item 6 was still open; the worker and both checks had been allowed for this project before:

```text
Limit: no new worker start after 200,000 reported tokens; a running one may go over.
 2. change these files: summary.json  [CANNOT BE BLOCKED]
 3. start a second AI agent, your worker: ... (stopped after 10 minutes)
 4. run this check: ...
 6. in the words of the agent: "Read the reporting guide at ..."  [CANNOT BE BLOCKED]
```

You say yes or no to each number. In OpenClaw a "yes" in the chat does not count, because an agent could write it too: you answer with one command in your terminal. Then the worker runs, 50 seconds in this case:

```text
Worker start 1: Isolation: worked in OpenShell sandbox ... Refused by OpenShell, from its log: 1 (POST .../stats).
                Taken back: summary.json. Sandbox deleted.
Check 1: Verification: verified
Worker tokens reported: 53174 of 200000 (measured)
```

In words: the job was done, one request the sandbox does not allow was blocked, one file came out, and TaskRail's checks passed. [The chat](examples/openshell_assessment/evidence/chat/transcript.md).

The chat's own tokens are not in that number. The sandbox is optional.

<a name="what-was-measured"></a>

## How much can TaskRail save you?

We benchmarked TaskRail against OpenClaw and Claude Code on small, made-up coding tasks, including the overhead of orchestrating workers and verifying their results.

| Workflow | Cost difference | Without TaskRail | With TaskRail | Tokens | Runs per side |
|---|---|---|---|---|---|
| **OpenClaw**, small worker model | **−74%** | $2.01 | $0.52 | +17% | 18 |
| **TaskRail's router** vs Claude Code, same model | **−40%** | $0.246 | $0.148 | −62% | 40 |
| **OpenClaw**, same model | −1.8% (unclear) | $2.01 | $1.98 | +9% | 18 |
| **Claude Code**, delegating small tasks | **+69%** | $1.29 | $2.18 | +254% | 20 |

**What the dollars count:** the total for all runs of a row, on each side. Compare within a row, never between rows.

**Hidden checks passed, with and without TaskRail,** in the order of the table: 14 and 14 of 18, 39 and 35 of 40, 15 and 14 of 18, 19 and 20 of 20.

**Where it does not help.** Handing small tasks from a strong Claude Code chat to a cheaper worker costs more, and passed one check fewer. With the same model in OpenClaw TaskRail saves nothing clearly: the 95% range goes from 31% less to 76% more. Some other ways of working [cost more or passed fewer checks](docs/SCOREBOARD.md#all-results).

**How 17% more tokens can cost 74% less.** OpenClaw alone used `gpt-6.2-sol` for everything. With TaskRail, `gpt-6.2-sol` kept the chat and `gpt-6-luna` was the worker. We set that worker model by hand; TaskRail did not choose it. Both parts got cheaper: the chat fell from $1.13 to $0.39, the workers from $0.88 to $0.13. 85% of the tokens ran on `gpt-6-luna`, which is 10 to 20 times cheaper per token. The saving comes from the cheaper model, not from fewer tokens.

**Limits of that result.** One of the six tasks made up more than half of the cost of OpenClaw alone, which never passed it. Without that task the saving is 55%, with 13 against 14 of 15 checks passed. `gpt-6-luna` for everything, without TaskRail, was cheaper still ($0.18) but passed only 10 of 18.

<details>
<summary><b>Rates used</b>, in dollars per million tokens</summary>

| Model | Fresh input | Cache read | Cache write, 5 min | Cache write, 1 h | Output |
|---|---:|---:|---:|---:|---:|
| `gpt-6.2-sol` | 2.00 | 0.10 | 2.50 ¹ | missing | 10.00 |
| `gpt-6-luna` | 0.10 | 0.01 | 0.125 ¹ | missing | 0.50 |
| `claude-sonnet-5-6` | 2.00 | 0.10 | 2.50 | 4.00 ² | 10.00 |
| `claude-haiku-5-5` | 0.10 | 0.01 | 0.125 | 0.20 ² | 0.50 |

¹ The benchmark has one cache write rate for this model and names no duration.<br>
² Never used: no 1 hour cache write was recorded.

Rates as recorded in the benchmark's price table; source page and date were not recorded. They are in the code for the [OpenAI models](bench/openclaw_arms/report.py) and the [Claude models](bench/claude_code/run.py). The two 1 hour rates come from our measuring relay, which is not published.

</details>

<sub>**Measured** on 23 December 2026. **Dollars** are API-equivalent list prices times reported usage, not invoices. **Models:** OpenClaw rows `gpt-6.2-sol`, with `gpt-6-luna` as the small worker; router row `claude-haiku-5-5` on both sides; delegating row `claude-sonnet-5-6` with a `claude-haiku-5-5` worker. **Included:** every model call of the counted runs, with chat, workers, corrections and failed runs. **Not included:** setup, development, and runs repeated after technical failures. The checks are programs and use no tokens. **[Raw data, success rates, method and how to repeat it](docs/SCOREBOARD.md)**</sub>

## Start

**A. Ask your agent.** Paste this into Claude Code, Codex or OpenClaw:

```text
Install TaskRail from https://github.com/dodge1218/taskrail-cli for me. First read its README and
docs/AGENT_QUICKSTART.md (for OpenClaw: integrations/openclaw/README.md). Tell me which integration fits here and
which project folder it would work in, and wait for my yes. Use a virtual environment and install from the cloned
folder by its path. Do not run remote install scripts, change my logins or sandbox settings, or approve tool calls
for me. If TaskRail is not available, stop and tell me.
```

Then ask in ordinary words: *"Use TaskRail for this: ... Budget 50,000 tokens and 10 minutes. Check: `pytest -q`."*

**B. Install it yourself**, then use `/taskrail`:

```bash
git clone https://github.com/dodge1218/taskrail-cli taskrail && cd taskrail
python -m venv .venv && source .venv/bin/activate      # Linux: python3; Windows: .venv\Scripts\activate
pip install .
python examples/first_run.py                           # pass, fail and approval: no key, no account, no model
```

| You use | Connect it | You type | Good to know |
|---|---|---|---|
| Claude Code | `claude mcp add taskrail -- /full/path/.venv/bin/taskrail-mcp`, copy the folders in [`skills/`](skills/) to `~/.claude/skills/` | `/taskrail` or plain words | once per project, allow a worker and a check: [how](docs/MCP.md) |
| Codex | `codex mcp add taskrail -- /full/path/.venv/bin/taskrail-mcp`, copy the folders in `skills/` to `~/.codex/skills/` | plain words | the same; unattended runs also need the tool approved |
| OpenClaw 2026.12.16 | `taskrail setup-openclaw --project FOLDER` | `/taskrail` or plain words | stop its gateway before the first setup: [guide](integrations/openclaw/README.md) |
| Any other agent | nothing | `taskrail` in a terminal | see below |
| Zen, optional | a compatible `zen` on your PATH | nothing extra | checks memory and load before a local worker starts; experimental |
| OpenShell, optional | [docs/OPENSHELL.md](docs/OPENSHELL.md) | "in the sandbox" | the worker's commands run in a sandbox; needs Linux, Docker, OpenShell and OpenClaw with its OpenShell plugin |

"MCP" is the usual way to give an agent extra tools; the commands above set it up. Before it is set up, `/taskrail` does nothing, and an agent may do the job without TaskRail and not say so. If an answer names no TaskRail verdict, assume it was not used.

By hand, in an empty folder. Type the lines after `$` as they are, in any shell (Linux, macOS, Windows cmd or PowerShell). The other lines are real output, shortened with `...`:

```console
$ taskrail init --name demo
$ python -c "open('worker.py','w').write('''open('hello.txt','w').write('hi')''')"
$ python -c "open('check.py','w').write('''assert open('hello.txt').read()=='hi' ''')"
$ taskrail new "write hello.txt" --deliverable hello.txt --check-command "python check.py"
$ taskrail run --adapter shell --command "python worker.py"
No context list yet: created one (2 files).
Worker finished (exit 0). Not checked yet. Next: taskrail proof --check-acceptance
$ taskrail proof --check-acceptance --strict
Verification: verified
$ taskrail gate publish
Blocked publish: proof exists but approval is not recorded.
$ taskrail approve --by you
Approved task ... Trust: local-unsealed ...
$ taskrail status
verdict: verified
```

`worker.py` stands for your agent's command. This approval is enough for local work; `taskrail gate publish` stays blocked until it is signed with a key ([trust boundary](docs/TRUST_BOUNDARY.md)).

## How it works

```mermaid
flowchart TD
    A["You: job, budget, check"] --> B["Your agent<br/>OpenClaw, Claude Code, Codex or a terminal"]
    B --> C["TaskRail: task with limits and a frozen check"]
    C --> D{"Your permission<br/>and room in the budget?"}
    D -- no --> X["Nothing starts"]
    Z["Zen, optional:<br/>is this computer free enough?"] -.-> D
    D -- yes --> E["Worker"]
    S["OpenShell, optional:<br/>sandbox around the worker"] -.-> E
    E --> F["TaskRail runs the check itself"]
    F -- failed --> G["Correction with the exact failure, same budget:<br/>once by itself in a chat, by you in a terminal"]
    G --> E
    F -- passed --> H["Verdict and receipt:<br/>what ran, what it used, what was checked"]
```

You choose the worker. With TaskRail's router you give a list of models, and it tries them in that order, within the caps you set. TaskRail does not steer what happens inside another agent.

- **One permission list.** Everything the job needs, asked once. A no holds until you change it. For the worker and the checks TaskRail enforces it; items marked CANNOT BE BLOCKED depend on the agent keeping to your answer.
- **Limits.** Time stops a running worker. Tokens stop the next start; a running worker can go over.
- **A check fixed beforehand.** Changing it after work began is noticed. Missing evidence is "inconclusive", never a pass. If the file changes afterwards, the approval no longer counts.
- **Corrections, not restarts.** A failed check goes back with its exact message.
- **Honest accounting.** Metered money, subscription use and free quota are kept apart. Unknown stays unknown.
- **Look back first.** `taskrail-audit` and `taskrail optimize` read your past usage and change no setting.

## What it does not do

TaskRail is a guard rail, not a sandbox and not malware protection. A program running under your user account can change its records. It cannot see usage that a worker does not report. A wrong check gives a wrong verdict, and checks run on your computer, outside any sandbox. If TaskRail itself is killed, a local worker goes on; TaskRail names it and starts nothing for that task until it has ended.

[PROTECTIONS.md](PROTECTIONS.md) lists each failure, what TaskRail does, what you must set up and what stays open, with the test for it. [What your agents might be doing while you're asleep](docs/WHILE_YOU_SLEEP.md) is useful even without TaskRail. Report a vulnerability as described in [SECURITY.md](SECURITY.md).

**With and without a sandbox.** In 16 recorded OpenClaw runs, a library in the project quietly tried to send made-up notes to a server. With OpenShell and a narrow policy none arrived, and the work was finished 4 out of 4 times. In plain Docker with network they arrived 4 out of 4 times, and a check we wrote for this rejected the result. One small example of ours, one machine: [the comparison](examples/openshell_assessment/README.md).

## What's next for TaskRail?

Next: better decisions about when to delegate, what context to keep, and where and when to run work. Also a live dashboard, voluntary savings reporting and more reproducible research.
The [roadmap](ROADMAP.md) says what works today and what is planned. It is a plan, not a promise.

## More

[Handbook](docs/HANDBOOK.md) · [For agents](docs/AGENT_QUICKSTART.md) · [Verification](docs/VERIFICATION.md) · [Architecture](docs/ARCHITECTURE.md) · [MCP](docs/MCP.md) · [Providers](docs/PROVIDERS.md) · [Resources](docs/RESOURCES.md) · [Research, with negative results](docs/RESEARCH.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Compatibility](docs/COMPATIBILITY.md) · [Changelog](CHANGELOG.md)

**OpenClaw Challenge, December 2026:** [parallel workers with one budget](examples/lanes/) and [the OpenShell comparison](examples/openshell_assessment/README.md).

**Contributing:** bug reports, adapters and [benchmark results](benchmarks/PROMPT.md) are welcome, see [CONTRIBUTING.md](CONTRIBUTING.md). Tests: `python -m unittest discover -s tests`.

MIT License. Third-party attribution: [NOTICE](NOTICE).
