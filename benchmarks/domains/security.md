# Profile: security research (alpha spec)

Scope: authorized work only. Use **authorized controlled fixtures** (local, deliberately vulnerable code with planted, known issues) and **sanitized historical evidence** (counts and outcomes with no target names, identifiers, endpoints or payloads). No live testing is added by this profile.

Unit of work: one hypothesis (a claimed weakness) taken through the workflow to an outcome.

| field | meaning |
|---|---|
| `outcome=verified` | independently reproduced by a check TaskRail ran (harness or planted-bug oracle), or by a named human review with a receipt |
| `outcome=false_positive` | claimed as verified by the worker or an early gate, then refuted |
| `outcome=rejected` | killed by a gate before being claimed (cost counted, no credit) |
| `outcome=inconclusive` | not resolved within budget |
| `human_review_minutes` | reviewer time spent on the hypothesis |

Computed: verified count, `false_positive_rate = FP / (verified + FP)`, rejected count, total human minutes, and cost per verified outcome for **each cost kind separately** (cash, ledger, API-equivalent, free credit, compute, subscription tokens). Compare a baseline workflow against the TaskRail-gated workflow on the same fixtures.

Rules: the oracle (not the model) decides `verified`; planted-bug fixtures must be fixed before arms run; report rejected hypotheses, never drop them; do not publish exploit detail, only counts and receipts.
