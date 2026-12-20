# The one prompt

Copy everything inside the box below into your coding agent (Claude Code, Codex CLI, or any agent that can run shell commands) in the repository or workload you want to measure. It benchmarks a baseline against a TaskRail-bounded run on tasks **you** choose, using only your own accounts, and prepares a sanitized file for review. It does not submit anything.

```text
You are running a TaskRail Proof Lab benchmark on my own workload. Follow https://github.com/dodge1218/taskrail-cli/blob/main/benchmarks/README.md exactly.

Rules:
- Spend only what I have already authorized. Before any paid call, tell me the cap and stop at it. Never read, print or copy credentials, keys or tokens.
- Install: pip install "taskrail @ git+https://github.com/dodge1218/taskrail-cli" (stdlib only). Work in a scratch directory; do not modify my repository.
- Choose 3 to 10 small tasks from my workload that each have an executable acceptance check (a test or script that exits 0 only on success). Write each check BEFORE running any arm. Do not change a check after seeing a result.
- Arms: A = baseline (your normal full-context way of doing the task). B = the same worker with TaskRail bounded context (only the files and records the step needs). Same model, same tasks, same budget, each task run at least 3 times per arm, order randomized.
- For every run: execute through TaskRail (`taskrail init/new/context/run`, then `taskrail proof --check-acceptance`), then
  `taskrail-bench record --run-id ID --task TASK --arm ARM --block K --tokens N --token-quality observed|reported|estimated --calls N` plus any cost flags I can actually support.
  Record failures; never drop or re-run a failed run. If tokens are unavailable, say so (token-quality estimated) instead of inventing a number.
- Keep money separate: --cash-usd (billed), --ledger-usd (list price x usage), --api-equivalent-usd (reference), --free-credit-usd, --compute-usd, --subscription-tokens. Leave a flag out if you do not know it.
- Then run: taskrail-bench export runs.jsonl --id <short-id> --evidence-class observational --title "..." --workload "<one sanitized sentence>" --model <model> --arm A=... --arm B=... --baseline A --created <today> --out benchmark.json
  (use --evidence-class controlled only if you froze the design and tasks in advance and wrote down the stopping rule first).
- Run: taskrail-bench validate benchmark.json. Fix every error. Show me the summary.
- Tell me plainly what the data does and does not show: report the paired success difference with its interval and the token change with its interval. A paired interval that includes 0 is "inconclusive", never "equal" or "no loss". Only if I declared a non-inferiority margin before the runs (`--margin`) may you say "non-inferior", and only if the tool says so. Do not claim savings the data does not support.
- Show me benchmark.json and open nothing. I will review it, then submit it with the "benchmark" pull request template.
```
