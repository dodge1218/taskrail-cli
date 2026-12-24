# TaskRail Optimize (optional skill)

This skill gives you a local, read-only assessment of where your AI workflow spends compute and money. It recommends at
most three experiments and changes nothing without your approval.

- It works **without TaskRail installed:** the analysis is one standard-library Python script.
- It is **optional:** TaskRail works without it.

## Install

The skill is a folder: `SKILL.md`, `scripts/assess.py` and `reference/*.md`. Copy the folder into your runtime's skills
directory.

| Runtime | Command | Status |
|---|---|---|
| Claude Code | `cp -r skills/taskrail-optimize ~/.claude/skills/` (or `.claude/skills/` inside one project) | Uses Claude Code's standard skill folder |
| Codex | `cp -r skills/taskrail-optimize ~/.codex/skills/` | For Codex versions that load skills from `~/.codex/skills`. Otherwise add to `AGENTS.md`: "For workflow cost audits follow skills/taskrail-optimize/SKILL.md" |
| OpenClaw | `mkdir -p ~/.openclaw/workspace/skills && cp -r skills/taskrail-optimize ~/.openclaw/workspace/skills/`, then `openclaw skills list` | Same steps as the TaskRail OpenClaw skill. If it is `excluded`, add `"taskrail-optimize"` to the agent's skills allowlist |
| No agent | `python skills/taskrail-optimize/scripts/assess.py --discover --period 7d` | Python 3.9+ |

The Codex and OpenClaw rows follow the existing TaskRail skill install steps. A fresh install of this skill on those
runtimes has not yet been timed.

## Ask your agent

> Audit my AI workflow using TaskRail Optimize. Identify where I am wasting computational resources and money.
> Recommend the three highest-value experiments. Do not change anything yet.

## What it reads

**Read:**
- token counts, model names, timestamps, tool names, tool-output sizes and hashed tool inputs;
- Claude Code transcripts, Codex rollouts, OpenClaw sessions and TaskRail ledgers;
- external API receipts, only if you give it a file.

**Processed in memory, never stored or reported:** the script decodes transcript lines that carry usage or tool
results, so message and tool-output text passes through memory. It keeps only counts, sizes, timestamps, model names,
built-in tool names and hashes (of sessions, working directories and tool inputs). MCP tool names are hashed too, because
they reveal which services you have connected.

**Never read:** credential files, files other than the usage logs listed above, anything on the network.

Parsed files are cached in `~/.taskrail/optimize_cache/` with the same reduced fields (no text, no paths; file names are
hashes); `--no-cache` turns that off. Use `--omit` to leave a
source out.

## Outputs

- **`--out assessment.md`:** the report.
  - It covers the resource profile and the accounting boundaries: parent, TaskRail workers, unmanaged workers,
    review, external, and total.
  - It shows cache economics, including a replay of your request intervals under 5-minute and 1-hour cache retention.
  - It ranks the opportunities with evidence labels and recommends a first experiment and the smallest configuration.
- **`--receipt baseline.json`:** aggregates only, for before/after comparisons.
- **Redaction:** all forms (also `--json`) are redacted with the TaskRail package's shared rules. A copy of the script used
  without the package shows model, tool and arm names it does not know as `name-<hash>`. `--raw` shows them as recorded; do
  not share that. Patterns cannot catch everything: read the report before sharing it.

## Limits

- **USD is MODELED** at list prices.
  - Subscription use is not billed per token.
  - Unknown models are left unpriced, never counted as free.
- **Outcomes are not in the logs.** Success and false-completion rates are unavailable unless you supply results
  (`--comparison`).
- **External spend is unmeasured** without receipts.
- **One-time setup** cannot be told apart from recurring work automatically; use `--period` or `--omit`.
- **Most findings are ESTIMATED or HYPOTHESIZED.** Only a controlled comparison makes one VERIFIED.
