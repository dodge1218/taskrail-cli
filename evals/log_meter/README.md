# log_meter: context-growth telemetry from local agent logs

Reads Claude Code transcripts (`~/.claude/projects/**/*.jsonl`) and Codex CLI/Desktop rollouts (`~/.codex/sessions/**/*.jsonl` and `~/.codex/archived_sessions/`). Prints aggregates only: no prompt text and no keys.

```bash
python evals/log_meter/telemetry.py out.json --start 2026-12-12T05:00 --end 2026-12-13T05:00 \
    [--ledger ~/.taskrail/spend.jsonl] [--home ~]
python evals/log_meter/classify.py cls.json --start 2026-12-12T05:00 --end 2026-12-13T05:00
```

Per session it reports:
- requests, input, cache reads, cache writes and output tokens
- context size at first, median, peak and last request, plus a 10-point curve
- **re-read factor**: cache-read tokens divided by peak context
- the number of requests returning under 200 output tokens while carrying over 100k context

`classify.py` counts sessions whose *tool calls* used TaskRail: the CLI, `.taskrail/` state, the router, or the skill file. It ignores system-prompt mentions.

Notes:
- Codex writes a resumed thread back into its original date folder. `telemetry.py` therefore scans every rollout written since the window start and counts only usage inside the window.
- Times are UTC. Both scripts count only activity inside `--start`/`--end`.
- Output JSON contains local session file names. Treat it as private.
