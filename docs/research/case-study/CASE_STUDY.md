# Case study: auditing our own Claude Code and Codex logs

Observational, one operator, one machine. Every figure below is read from `audit.json` produced by `taskrail audit` (sanitized output in `examples/audit/`). Labels: **MEASURED** (from provider usage fields or a controlled run), **MODELED** (arithmetic on stated assumptions), **NOT VERIFIED**.

## Data

| | |
|---|---|
| Files / sessions | 766 / 251 (99 Claude Code, 152 Codex), 4.06 GB, about 3 months |
| Model calls after dedup | 61,257 (24,780 duplicate streamed records merged inside files, 29 calls repeated across resumed files) |
| Tokens processed | 9.72B: 97.8% cache reads, 36M output |
| Claude cost | $1,744 API-equivalent (priced models only). **Subscription: billed cash is not in the logs.** TaskRail-routed calls settled $1.67 in cash; that is a different population and is not a comparison |
| Codex cost | not computed: the Codex models in these logs have no price entry, and I did not invent one. Codex is analysed in tokens |
| Two focus datasets | `dev_project` (TaskRail development, 8 sessions, 553M tokens, $156) and `research_project` (a research-engineering project, 8 sessions, 349M tokens, $102). Selected by working directory / project text, propagated to subagent logs |

Reproduce the "sessions over 100M tokens" claim: 22 sessions are at or above 100M cumulative tokens (12 Claude, 10 Codex). This working session, rebuilt from raw transcript, is 105.98M tokens over 590 calls and 12 subagent files. The earlier `usage.py` figure (101.8M) was taken before the session finished. Its dollar figure ($84) prices every token at a flat Opus rate. The audit prices each model at its own rate, so the dollar numbers differ by definition, not by error.

## Where the Claude money goes (MEASURED, API-equivalent)

| token type | tokens | $ | share |
|---|---|---|---|
| cache read | 3.40B | 650.85 | 37% |
| cache write | 120.0M | 632.93 | 36% |
| output | 21.9M | 460.48 | 26% |
| fresh input | 0.05M | 0.20 | 0% |

Caching works, and cache reads are not waste. The surprise is cache **writes**: 120M tokens cost as much as 3.4B cache reads. **34.5% of all cache-write tokens re-wrote a prefix that had already been written once** (idle gap or early loss), 41.4M tokens.

## Findings

**1. Subagents are half of Claude cost (MEASURED), and most of that is one model.** 477 subagent logs processed 1.32B tokens (37% of Claude tokens) for $867 (49.7%). Opus 5.5 subagents alone: 9,738 calls, $678. Only 819 of 11,823 subagent calls ran on Sonnet 5.5. This is not concentrated in the two focus datasets, where subagents are 25% (research) and 15% (TaskRail development) of cost. The "small delegation" pattern (at most 3 calls, over 100k tokens processed) is real but minor: 27 cases, 4.15M tokens, 0.04% of all tokens. Subagents re-reading a result another agent already fetched: 312 calls, about 0.27M estimated tokens (immaterial).

**2. The always-present prefix is large (MEASURED).** Median first-call context is 62k tokens for Claude main sessions and 73–76k in the two focus datasets. Carrying it costs 32% of Claude cache reads, $204 (11.7%). **Controlled before/after** (`prefix_experiment.py`, six Haiku calls, interleaved, same prompt and directory, no API key): default config 62,391 context tokens per call, with MCP servers and skills disabled 28,750. That is −33,641 tokens (−53.9%), identical on all three runs of each arm, 6/6 outputs exactly correct. It is a measured effect on a trivial prompt, not a task-level saving. The lean arm also removes the capabilities.

**3. Idle gaps rebuild whole contexts (MEASURED cost, avoidable share unknown).** 281 rebuilds after an idle gap longer than the 1-hour cache TTL in force (99% of cache writes in these logs were 1-hour writes) re-wrote 39.8M tokens, $205 over a cache hit (11.8%). This follows from idle time between prompts. No tool setting fixes it.

**4. Tool behavior is a small fraction (MODELED).** Repeated tool calls with byte-identical results, oversized results carried forward, and cache loss while the TTL was live come to $53 on Claude (3.1%): redundant repeats 364 calls / $24.59, oversized results 207 / $17.40, early invalidation 13 / $11.29. Codex has more of it relative to its size: 705 redundant repeats (566 are `wait` / `wait_agent` polling with an identical result), 983 results over 8k tokens, 77 early cache losses, together about 579M token-reads, 9.4% of Codex tokens processed (unpriced). In the two focus datasets this category is about 2% of cost.

## Modeled opportunities

| | Assumption | Modeled | Not verified |
|---|---|---|---|
| Subagent model tier | Opus 5.5 subagent calls ($678) run at Sonnet 5.5 list prices (half), same tokens | −$339 (19% of Claude) | that Sonnet matches Opus on these tasks |
| Prefix | the measured 33.6k reduction applied to every Claude call | up to −$142 (8%) | upper bound: earlier logs ran smaller prefixes, and lean mode removes tools |
| Tool behavior | no repeat of unchanged results, results bounded to 2k tokens | −$53 (3%) Claude, up to 9% of Codex tokens | that the agent succeeds with less output |

These are **MODELED upper bounds, not savings.** Nothing here shows a task still succeeds after the change. A measured claim needs the paired benchmark in `bench/` with an independent success check, which has not been run.

## Missing telemetry and limits

- Billing is not in transcripts. Codex model prices and Codex cache-write counts are absent. 63.6% of tokens are unpriced.
- Files without the 1-hour/5-minute write split default to a 5-minute TTL (75M write tokens). That can overstate early loss in older logs.
- Tool-result tokens are estimated as characters ÷ 4. Latency comes from timestamps, with idle time excluded from active time.
- Work counts (4,778 edit calls, 78 commits, 640 test runs) are proxies. Task success was not measured, so there is **no cost per verified task** here. The primary FinOps metric needs a verifier.
- Logs are live and the audited session is still writing, so repeated runs differ by about 0.1%.
- Our own sessions are not a representative sample of anyone else's workload.

## Reproduce

```
taskrail-audit --out out --prices ~/.taskrail/router.json --billing subscription \
  --anonymize-models --tag 'dev_project=<text in your cwd>' --cache .audit-cache
python docs/research/case-study/prefix_experiment.py       # six tiny Haiku calls on your subscription, no API key
```
