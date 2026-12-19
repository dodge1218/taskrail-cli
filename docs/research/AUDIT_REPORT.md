# Where does agent inference actually go? A local audit of 61k model calls

**Question.** For operators running many coding agents, how much of the token bill is avoidable, and what is it? **Method.** `taskrail audit` reads Claude Code and Codex transcripts locally (no network, no credentials, no model calls), deduplicates streamed and resumed records, and derives every figure from provider usage fields. Method and limits: `docs/research/AUDIT_METHOD.md`. Case study: `docs/research/case-study/CASE_STUDY.md`.

**Data.** One operator, 3 months, 251 sessions, 61,257 deduplicated calls, 9.72B tokens processed. Claude API-equivalent: $1,744 (subscription, so not billed cash). Codex analysed in tokens only (no price entry; none invented).

## What we found

1. **Caching is working and is not the problem.** 97.8% of input tokens are cache reads. Cache **writes** are the surprise: 120M tokens cost $633, as much as 3.4B cache reads ($651). **34.5% of write tokens re-wrote a prefix that already existed** (idle gap or early loss). *(MEASURED)*
2. **Subagents were 49.7% of Claude cost ($867), and one tier dominated.** Opus 5.5 subagents: 9,738 calls, $678. Only 819 of 11,823 subagent calls ran on Sonnet 5.5. *(MEASURED)* At Sonnet 5.5 list prices the same tokens would cost half: **−$339 (19%)**. *(MODELED; assumes equal task success, not verified)*
3. **The always-present prefix is 62k tokens (Claude main median).** A controlled before/after, six Haiku calls, interleaved, same prompt: default config 62,391 tokens per call, MCP and skills off 28,750 (**−53.9%**, identical on every run, 6/6 exact outputs). *(MEASURED, trivial prompt; the lean arm also removes capabilities.)* Applied to every call it is worth up to $142 (8%). *(MODELED upper bound)*
4. **Idle-gap rebuilds** cost $205 over a cache hit (11.8%). *(MEASURED cost, avoidable share unknown; no tool setting fixes idle time.)*
5. **Tool-behavior waste is small on Claude and larger on Codex.** Identical-result repeats, oversized results carried forward and early cache loss: $53 (3.1%) on Claude. On Codex, 1,765 events, about 579M token-reads, 9.4% of tokens, of which 566 are `wait` polling with an identical result. *(MODELED)*

## Three largest actionable opportunities (by modeled value)

| # | Lever | Modeled | Evidence | What would make it a result |
|---|---|---|---|---|
| 1 | Run subagents on the cheaper tier by default | −$339 (19%) | measured spend by role and model | paired run, same tasks, independent pass/fail |
| 2 | Shrink the always-loaded prefix | up to −$142 (8%) | measured −53.9% prefix; corpus sensitivity | task-level run of lean vs full config |
| 3 | Stop polling for unchanged results; bound large tool output | −$53 Claude, 9% of Codex tokens | measured counts | same pairing |

In the two datasets we expected to show polling and oversized context (TaskRail development, a research project), tool-behavior waste was about 2% of cost. The expected pattern is not there. The money is in model tier and prefix.

## What this is not

Not measured savings: every modeled figure assumes the agent behaves identically after the change. Not cost per verified task: transcripts do not say whether work succeeded, so the audit reports consumption plus proxy counts (4,778 edits, 78 commits, 640 test runs). Not a sample of your workload: one machine, one operator.

**Run it on yours:** `taskrail-audit --out out --billing subscription` reads `~/.claude/projects` and `~/.codex/sessions` read-only and writes `audit.md` and `audit.json` with numbers only. A 4 GB corpus took about 80 s.
