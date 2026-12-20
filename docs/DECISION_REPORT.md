# Decision report: native orchestration, ContextClaw and TaskRail (2026-12-20)

Evidence labels: MEASURED (run here), VERIFIED-SOURCE (read in code or official docs), REPORTED (secondhand), NOT MEASURED. No money was spent on any item below.

## 1. What native functionality already solves
- **OpenClaw** (VERIFIED-SOURCE): a context-engine slot (`plugins.slots.contextEngine`), per-model `contextTokens` runtime caps independent of `contextWindow`, and a hard minimum context of 16,000 tokens in the installed 2026.4.9 and 4,000 on current main.
- **Claude Code** (VERIFIED from official docs): `CLAUDE_CODE_AUTO_COMPACT_WINDOW` (documented minimum 100,000), `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` (1-100), `autoCompactWindow` for subagents and as a setting, PreCompact (can block or add instructions) and PostCompact hooks, API tool-result clearing. Compaction is a separate summarization request; whether the session blocks while it runs is **not documented and not measured here**.
- Consequence: a conservative native configuration (smaller windows, hooks) is available without TaskRail. We have **not** benchmarked it against TaskRail arms; the six-arm comparison (native subagents, native + tuned context, TaskRail with and without ContextClaw) was **not run**, because it needs substantial prepaid capacity and a design the owner has not approved.

## 2. What ContextClaw still contributes
- VERIFIED-SOURCE: its reduction is deterministic and runs synchronously inside the context engine's `assemble` (type, age and size rules; extractive truncation to first and last characters with cold-storage pointers); there are no model calls in the reduction path. That supports the owner's observation that it works without an inference pause, **but a runtime latency comparison against native compaction was not measured**.
- MEASURED offline (replay, no inference): ContextClaw-style truncation alone loses mid-document rules (12% of required rules visible vs 44% for Exp. 3's retrieval and 100% with a protected ledger), and its truncation rewrites the cached prefix (modelled 12-18k tokens per task). Pruning is a cost lever, not a retention mechanism, and needs protection.

## 3. What TaskRail contributes beyond native orchestration (honest)
Independent acceptance checks and proof receipts, human approval gates, one cross-runtime resource ledger (metered / subscription / free kept apart), and policy routing that fails closed. Native subagents do not provide these. For context reduction alone, TaskRail has **no demonstrated advantage over tuned native settings**; its measured context result (Exp. 2, 73% fewer tokens) is against a full-history baseline with no quality parity established.

## 4. Best measured configuration
None can be named. Measured: Exp. 2 bounded context (-73% tokens per run, quality parity not established), Exp. 3 failures (omission of the changelog rule), and the replay above. The smallest configuration supported by the replay is **delivery + failed-check-directed recovery (arm V)**: zero extra inference, rule visible 81% vs 44% on the development set and 6/6 vs 5/6 on a small unseen set. Whether it preserves *task success* is unmeasured.

## 5. Does the combined architecture preserve task quality?
Not shown. Retention (rule visible) is not compliance (rule obeyed); the cited ARCBench result is that most violations happen while the rule is still in context. No compliance measurement exists for any new arm.

## 6. Claims that can legitimately appear in an advertisement
Allowed: Exp. 2 figures (73% fewer processed tokens per run, 72% per verified success, 36% lower ledger cost per verified success; 798 controlled executions) **with** "small model, quality parity not established, ledger prices not invoices"; "TaskRail runs the acceptance check itself"; the replay result "the Exp. 3 changelog failure was a delivery omission" (offline). A trivial OpenClaw task processed 60,780 tokens of which 98.7% of input tokens were cache reads (MEASURED, see below).
Not allowed: any statement of savings versus native subagents, "transparent context reduction" for TaskRail, compliance gains, or the "349.8M of 358.2M (97.7%)" Claude Code audit figure: **it could not be reproduced** from the audit data on disk (the cached audit sessions give 3,990M cache reads of 4,123M processed, 96.8%); use it only after the owner confirms its source.

## 7. The 59,961 cached tokens in the OpenClaw demonstration (MEASURED)
The Codex transcript shows two model calls in the demo window, with input 30,094 (29,870 cached) and 30,686 (30,091 cached): 59,961 cached in total. The prefix was ~21,000 tokens of OpenClaw's own system prompt (first call of the session: 21,064 input) plus a resumed session that had accumulated earlier probe turns (23k, 26k, 30k). So a trivial task re-read a ~30k prefix twice. Cheap per token, but it shows the fixed cost of an agent runtime's prompt, and that resuming a session carries its history.

## 8. What remains unverified
Six-arm benchmark and any compliance effect; native compaction latency; MCP tool calls through OpenClaw; OpenShell (not investigated here, see the challenge notes); RTK and TokenPilot integration (candidates, untested); ContextClaw end-to-end on a current OpenClaw; the second host; the owner's cache-read audit figure.
