# Example audit: one developer machine, Claude Code + Codex logs (own data, anonymized)

Generated locally by `taskrail audit`. No network, no credentials, no model calls. Contains numbers and tool/model names only: no prompts, code, paths or outputs.

## Scope and deduplication
- Files: 766 (4,063,966,653 bytes), sessions: 251, model calls after dedup: 61,458
- Duplicate records dropped: 25,013 inside files (streamed blocks of one message), 29 across files (resumed or forked sessions)
- Assistant records without usage telemetry: 0

## Tokens
| fresh input | cache write | cache read | output | total processed | cache-read share of input |
|---|---|---|---|---|---|
| 94,037,290 | 120,646,388 | 9,514,968,309 | 36,449,968 | 9,766,101,955 | 97.8% |

Cache reads are the cheap, intended path. They are not counted as waste. Only the operations below are analysed as avoidable.

## Cost
- API-equivalent at list prices: **$1,756.63** (assumed price table; cache-write prices are assumptions; see method)
- API-equivalent by token type (priced models): fresh input $0.20, cache write $636.04, cache read $655.37, output $465.02
- Billed cash: not observable from transcripts (billing mode `unknown`).
- Unpriced models (excluded from $): {"unpriced-model-1": 143418, "unpriced-model-2": 755426777, "unpriced-model-3": 1280171232, "unpriced-model-4": 2018881987, "unpriced-model-5": 1098486822, "unpriced-model-6": 42349202, "unpriced-model-7": 826223959, "unpriced-model-8": 9138345, "unpriced-model-9": 156091181}

## Context
- First-call (fixed) context, median: main 43,042 tokens, subagent 38,085 tokens
- Context growth per call: median 889, p90 4,717 tokens; compactions/resets detected: 310
- Fixed-prefix re-reads: 2,215,657,637 tokens = 23.3% of cache reads (cost of carrying the prefix; not waste); about $206.04 of API-equivalent cache-read cost on priced models

## Cache rebuilds
- Cache write tokens in files using a 1-hour TTL: 45,506,451; 5-minute or unspecified: 75,139,937. Rebuilds are judged against the TTL in force for each file.
- Early invalidation (prefix lost while the TTL was still live): 90 events, 8,891,242 tokens rewritten (actionable)
- After an idle gap longer than the TTL: 438 events, 62,560,106 tokens (follows from the idle time between prompts, not from tool behavior); extra cost vs a cache hit on priced models: $204.95
- Share of all cache-write tokens that rebuilt a prefix already written once (idle gap or early loss): 34.3%
- Compaction/reset events: 310

## Tool calls
- Calls: 62,864; top: exec 33,586, Bash 15,780, Read 1,893, wait 1,636, Write 1,318, WebFetch 1,218, PowerShell 1,106, send_message 838
- Repeats whose result was byte-identical to the previous result of the same call: top wait 360, wait_agent 206, Read 164, ToolSearch 133, exec 85
- Oversized results (>= 8,000 est. tokens): 1,190

## Subagents
- Subagent files: 477, calls: 11,823, tokens processed 1,317,075,506 (13.5% of all), API-equivalent $866.97 on priced models, summed first-call context: 19,263,109 tokens
- Small delegations (<=3 calls, >100k tokens processed): 27 (4,150,863 tokens)
- Tool calls repeated across agents with identical results: 312 (~274,875 est. tokens)

## Latency
- Span 25,811,709s, active 977,306s, idle gaps 24,997,944s. Model turn median 4.51s (p90 18.25s); tool wait median 0.85s (p90 10.3s)

## Observed work (PROXY, not verified success)
- Edit calls 4,788, commits 79, test runs 676

## Largest actionable opportunities (MODELED, upper bound, not measured savings)
$ covers priced models only (36.6% of tokens are priced); events and tokens cover every model.

| rank | opportunity | events | token-reads avoidable (all models) | modeled API-equiv $ (priced models) | events unpriced |
|---|---|---|---|---|---|
| 1 | redundant_unchanged_calls | 1,069 | 140,066,558 | $24.59 | 705 |
| 2 | oversized_results_capped_2k | 1,190 | 504,656,486 | $17.40 | 983 |
| 3 | early_cache_invalidation | 90 | 8,891,242 | $11.29 | 77 |

Models: `oversized_results_capped_2k` = carry-forward cost removed if every tool result over 8k est. tokens were bounded to 2k; `redundant_unchanged_calls` = carry-forward plus the round trip of a repeat call whose result was identical; `early_cache_invalidation` = rewritten prefix priced as cache read instead of write. Each assumes the model would otherwise behave identically.

## Decision-reuse headroom (CEILING, Claude transcripts only)
- Requests that emitted only tool calls right after a clean tool result: 15,231 of 20,362 tool-using requests (74.8%); 2,308,772,291 tokens, $1,097.22 API-equivalent on priced models.
- Narrow case, shell command after a clean shell command: 10,187 requests, $640.28. Runs of 2+ such requests in a row: 2,182.
- Recurring structure (shell chains): 0.0% of those requests repeat a literal command pair seen in 2+ sessions ($0.00); 32.7% match the most common successor shape out of sample ($71.65). Top shape pairs: other+ then other+ (1,256), grep+ then grep+ (421), grep+ then sed+ (354), cat+ then cat+ (338), sed+ then sed+ (273)
- This bounds what guarded decision reuse (HarnessMM-style) could address. A log cannot show whether the next action was knowable one step earlier, so it is NOT a saving estimate and overlaps the opportunities above.

## Cost by role and model (top rows; $ on priced models)
| role | model | calls | tokens | API-equiv $ |
|---|---|---|---|---|
| subagent | claude-opus-5-5 | 9,738 | 1,073,067,076 | $678.16 |
| main | claude-opus-5-5 | 5,423 | 1,178,844,844 | $427.05 |
| main | claude-mythos-5-2 | 1,587 | 447,664,599 | $262.95 |
| subagent | claude-mythos-5-2 | 685 | 105,264,344 | $133.95 |
| main | claude-sonnet-5-5 | 2,788 | 496,776,509 | $105.49 |
| main | claude-opus-4-8 | 318 | 74,501,790 | $53.84 |

## Largest sessions (ids are hashes)
| session | source | calls | total tokens | API-equiv $ |
|---|---|---|---|---|
| 1e2ca5420417 | codex | 11,805 | 2,015,623,466 | $0.00 |
| d7a2008c153c | codex | 6,494 | 951,901,568 | $0.00 |
| c31d46022704 | codex | 4,490 | 669,056,762 | $0.00 |
| 35c331225dfc | claude | 5,619 | 603,935,600 | $389.00 |
| db3a0f0790e3 | codex | 2,165 | 584,188,872 | $0.00 |

Sessions at or above 100M tokens: 22. Fixed-prefix sensitivity: every 10,000 tokens removed from the always-present prefix is worth about $42.37 of cache reads across priced calls (MODELED, excludes first-write cost).

## By source
| source | sessions | calls | total tokens | API-equiv $ |
|---|---|---|---|---|
| claude | 99 | 22,417 | 3,579,332,450 | $1,756.63 |
| codex | 152 | 39,041 | 6,186,769,505 | $0.00 |

## Limits
See docs/research/AUDIT_METHOD.md. Short version: token counts come from provider usage fields; tool-result tokens are estimated from length; billing is not in transcripts; success is not observable without an independent check; modeled figures are not measured savings.
