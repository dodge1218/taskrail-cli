---
name: taskrail-stats
description: Show how much TaskRail has saved and what it has used, from the local ledger. Use when the user asks "how much has TaskRail saved me?", wants weekly, monthly or lifetime savings, a run rate, or a cost breakdown.
---

# TaskRail stats

1. Run `taskrail stats`. It reads local files only and makes no model calls. Options:
   - `--weekly`, `--monthly` or `--lifetime` for one period;
   - `--cost` for the resource breakdown;
   - `--json` for exact values;
   - `--export FILE` to back up the ledger.
2. Relay the output briefly. Keep its labels:
   - **verified:** a matched comparison with deterministic checks.
   - **estimated:** from a configured baseline.
   - **manual:** self-reported.
   - Actual cash, modeled (API list price) and subscription amounts are separate. Never add them together.
3. **ASRR** (annualized savings run rate) is net savings ÷ days covered × 365. It is a rate, not money saved. Never
   add it to the totals.
4. **If no savings are recorded**, say so. Resource use alone is not a saving. Savings need a baseline:
   - a matched comparison;
   - `taskrail stats --set-baseline 0.45 --baseline-version <source>`, which gives ESTIMATED savings and should only be
     set when the user approves the source;
   - a manual report.
5. **To start tracking** a TaskRail spend ledger: `taskrail stats --import-ledger PATH`. It is safe to repeat; nothing
   is counted twice.

Do not compute statistics yourself with a model. The command already did it.
