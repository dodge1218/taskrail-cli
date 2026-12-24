# `taskrail audit`: method and limits

A local, deterministic audit of Claude Code and Codex transcripts. It makes no network calls, needs no credentials, and only opens transcripts for reading. It reports numbers and whitelisted tool/model names, never prompts, code, paths or tool output.

```
taskrail-audit [PATHS...] --out DIR [--prices FILE] [--billing subscription|api|unknown]
               [--spend-log LEDGER] [--tag NAME=TEXT] [--since YYYY-MM-DD] [--cache DIR] [--limit NAME=N]
python -m taskrail.audit ...        # same thing
```

With no paths it reads `~/.claude/projects` and `~/.codex/sessions`. Output: `audit.md` (human) and `audit.json` (machine).

## Principles (and where they come from)

| Practice | How it is applied here |
|---|---|
| FinOps unit economics (cost per unit of delivered value, not total spend) | The target metric is resource consumption per *independently verified* successful task. Transcripts alone cannot verify success, so the audit reports consumption plus **proxy** work counts (edits, commits, test runs) and says so. A real per-task figure needs a verifier, which is what `bench/` provides. |
| Profiling (measure, attribute, rank; don't assume) | Every metric derives from provider usage fields and timestamps. Only operations that can be isolated are called avoidable. The rest is reported as the cost of the mechanism. |
| Controlled experiments (paired, pre-registered, one variable) | Modeled savings are labelled MODELED. Measured before/after claims need the paired protocol in `bench/README.md`. The audit never reports a modeled figure as a result. |
| Observer effect | Parsing is read-only and costs CPU seconds, not tokens. Observer time is written into `audit.json`. |

## What is measured

All token figures come from the provider `usage` fields in the transcript, deduplicated.

- **Tokens**: fresh input, cache write, cache read, output. Claude reports these separately. For Codex, `input_tokens` includes cached tokens, so fresh = input − cached − write.
- **Deduplication**: Claude Code writes one record per content block, so one model call appears several times with identical usage. Calls are keyed on `(message id, request id)` and merged. Resumed or forked sessions copy history into new files, so a second pass drops any call already seen in another file. Codex calls are keyed on `response_id`. Codex also logs the same usage twice (`token_usage_record` and `token_count`). One source is chosen per file. Both counts are shown in the report scope.
- **Context per call** = fresh + cache write + cache read.
  - *Fixed overhead* is the first-call context, the system prompt plus tool definitions. *Fixed-prefix re-reads* is the smallest of the first three calls' contexts times the remaining calls.
  - *Growth* is the positive context change between consecutive calls.
  - *Compaction or reset* means context fell below 60% of the previous call, with the previous call above 20k tokens.
- **Cache rebuilds**: a call is a rebuild when most of the previous context was not read (read < 50% of previous context, and the missed portion > 50%).
  - *early_invalidation*: the gap since the previous call was ≤ 300 s, so the prefix changed. This is actionable.
  - *ttl_gap*: the gap was longer than the TTL in force. This follows from idle time, is reported, and is excluded from the avoidable ranking.
  - The TTL is read per file from the usage records: Claude splits cache writes into 5-minute and 1-hour. A file counts as 1-hour when at least half its write tokens were 1-hour writes. In our own logs 99% were, so a fixed 5-minute assumption would have misclassified most rebuilds. Logs without the split (Codex, older Claude logs) fall back to 5 minutes, which can overstate early loss there.
- **Tool calls**: each call is keyed on a hash of the tool name and normalized input (description, timeout and background flags are dropped). Each result is hashed. A call is *redundant-unchanged* when the same key in the same session, counting parent and subagents, returned a byte-identical result before. A repeat whose result changed is legitimate polling and is **not** counted.
- **Oversized results**: tool results over 8,000 estimated tokens. Tokens are estimated as characters ÷ 4 (ESTIMATE).
- **Carry-forward**: a tool result stays in context and is re-read on every later call until the next compaction. Its modeled cost is `tokens × (cache-write price + (later calls − 1) × cache-read price)`.
- **Cost by role and model**: calls, tokens and API-equivalent dollars for main sessions and subagents, per model. This is where a model-tier mismatch shows up.
- **Subagents**: per-agent first-call context, count of small delegations (≤ 3 calls but > 100k tokens processed), and tool calls repeated across agents with identical results.
- **Latency**: model turn is the time from the preceding non-assistant record to the call's first record. Tool wait is from tool use to its result. Active time sums record gaps ≤ 300 s. Longer gaps are idle. These are timestamp estimates.
- **Work proxies**: counts of edit-tool calls, `git commit` commands and test-runner commands. A command having run is not evidence it succeeded.

## What is *not* waste

Cache reads, the fixed prompt prefix, compaction, TTL-driven rebuilds and first-time ingestion of evidence are not classified as avoidable. Only (a) repeats of unchanged results, (b) tool output carried forward far beyond need (modeled against a 2k-token cap), and (c) cache rebuilds with no idle gap are ranked.

## Cost

- **Other tools' dollar figures can differ by definition.** A tool that prices every token at one flat rate (for example a flat Opus rate) reports a higher number than a per-model table. Neither is an invoice.
- **API-equivalent** uses a per-model price table (built-in defaults or `--prices`, which also accepts a TaskRail `router.json`). Unknown models are listed as unpriced and never guessed. Cache-write prices default to 1.25× input and Haiku cache prices are assumptions. Check them.
- **Billed cash is not in transcripts.** `--billing` is recorded as stated. `--spend-log` adds settled cash from a TaskRail ledger (settle rows only; reservations are holds, not charges). Subscription usage has zero marginal cash and a hypothetical API-equivalent value. The two are never added together.

## Modeled opportunities

| Name | Definition | Assumption |
|---|---|---|
| `oversized_results_capped_2k` | carry-forward cost removed if each result over 8k tokens were bounded to 2k | the agent still succeeds with less output |
| `redundant_unchanged_calls` | carry-forward + that call's share of its round trip | the agent would not need the repeat |
| `early_cache_invalidation` | rewritten prefix priced as read instead of write | the prefix could have stayed stable |

These are upper bounds on avoidable cost under their stated assumptions. They are not savings. Turning one into a measured result needs a paired before/after run with an independent success check.

## Limits

- Only regular files are read. Links below a folder you name are not followed, but counted in the report; name a linked folder itself to audit it. A linked output folder or report file is refused.
- One audit reads at most 200,000 files, 1 TiB, 500 million records and 20 million calls (`--limit NAME=N` changes it). When it reaches a limit, or cannot read a file, the report starts with PARTIAL COVERAGE.
- Transcripts record what the client logged. Missing usage records are counted and shown, not imputed.
- Token estimates for tool output (chars ÷ 4) are coarse. Counts of calls, cache rebuilds and provider-reported tokens are exact to the log.
- Hashes compare results for equality only. Equal hashes mean equal text, not equal meaning.
- Claude Code and Codex log formats change between versions. Parsers tolerate unknown fields, but a format that lacks usage records yields zero calls for that file, visible in the scope counts.
- Tags (`--tag NAME=TEXT`) label a file if the text appears anywhere in its raw bytes. Only the tag name is reported. Tags can overlap.
- Proxy work counts are not task success.

## Decision-reuse headroom (added for HarnessMM comparison)
A Claude request counts as a candidate when it emitted only tool calls (no text block) and every tool result of the previous
request came back without `is_error`. The narrow case also requires shell tools on both sides. Costs are the whole request at
list price. This is a ceiling for guarded decision reuse (see docs/research/HARNESSMM_INTEGRATION.md): a log cannot show whether the action
was knowable earlier, so it is not a saving, overlaps every other opportunity, and is Claude-only (Codex logs keep no per-request text).
Only lengths of text blocks are read; text is never stored or exported.
