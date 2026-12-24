# TaskRail 0.2.1 (alpha)

**Give your AI agents a budget, not just a task.**

## New
- **One request does the whole job.** In OpenClaw, Claude Code or Codex, an agent calls `taskrail_do`: task, permission, worker, check, and one correction with the reason the check gave.
- **Permission up front.** The agent shows one numbered list; you answer `all`, `1,3` or `all except 4`. A yes in the chat does not count, because an agent could write it too.
- **OpenShell sandbox.** A task can demand that its worker runs only in the sandbox you confirmed. Files it did not declare stay out, and refused requests are part of the result. [OPENSHELL.md](OPENSHELL.md)
- **Dollar limits**, `taskrail budget`, and clear words for how a worker ended.
- **Setup for OpenClaw in one command:** `taskrail setup-openclaw --project FOLDER`.

## Changed
Approvals are separate signed records and must be made again; four things behave differently. See [MIGRATION_0.2.1.md](MIGRATION_0.2.1.md). Everything else is in the [changelog](../CHANGELOG.md).

## Results, good and bad
The [scoreboard](SCOREBOARD.md) has every number with its conditions. In short: with a small worker model and a check, one small test cost 74% less than OpenClaw alone on a strong model (55% without one task). With the same model on both sides we could show no saving, and handing over a tiny job cost 69% more. The earlier figures of 73.5% fewer tokens and 48% lower cost are replaced by a repeat with other results.

## Limits
Alpha. "Verified" means that your checks passed, nothing more. Token limits depend on what a worker reports. Without the OpenShell setting, a worker runs with your own rights. [PROTECTIONS.md](../PROTECTIONS.md) says for each protection what stops and what does not.
