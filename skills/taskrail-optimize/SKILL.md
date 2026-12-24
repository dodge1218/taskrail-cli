---
name: taskrail-optimize
description: Audit the user's existing AI workflow for avoidable compute and money (cache economics, long sessions, subagents, AI review, tool output, model choice, external APIs) with a local read-only script, then recommend at most three measured experiments. Use when the user asks where their AI spend goes, how to cut tokens or cost, or to assess their workflow before adopting TaskRail. Changes nothing without approval.
---
# TaskRail Optimize

Diagnose first, optimize selectively, measure the real improvement. The goal is lower cost per useful outcome, not more TaskRail.
TaskRail does not need to be installed. Recommending "keep your current setup" is a valid result.

## Steps

1. **Ask before reading.** Confirm the period (default 7 days), which runtimes to include, and anything to omit
   (`--omit claude,codex,openclaw,taskrail,external`). Only usage logs are read, never credentials.
2. **Run the deterministic analysis.** Don't read log files yourself:
   ```
   python <skill_dir>/scripts/assess.py --discover --period 7d --out assessment.md --receipt baseline.json
   ```
   - Add `--external receipts.jsonl` if the user has external API receipts. The format is in `reference/external-apis.md`.
   - Add `--comparison results.jsonl` if paired with/without results exist.
   - Use `--claude-dir`, `--codex-dir`, `--openclaw-dir` and `--ledger` for logs in non-default places.
   - The script uses no model tokens and caches parsed files, so a rerun is cheap.
3. **Present `assessment.md` as written.** Keep the evidence labels OBSERVED / ESTIMATED / HYPOTHESIZED / VERIFIED.
   - "Addressable" is an upper bound, not a saving. Never turn it into a promised percentage.
   - Say plainly what is unavailable. Unmeasured is not zero.
4. **Recommend the top three and pick one first experiment.** Open the matching reference file only for the
   opportunities that were actually found:
   - cache, long sessions or multiple projects: `reference/cache-economics.md`;
   - subagents, review or verification: `reference/subagents-and-verification.md`;
   - external APIs: `reference/external-apis.md`;
   - experiment design and the report fields: `reference/experiments.md`;
   - what is validated vs experimental: `reference/capabilities.md`.
5. **Get approval before changing anything,** whether a configuration change, a paid run or an external action. Then
   run the experiment on comparable work with the same model and the same checks. Rerun `assess.py` for the
   same-length period and compare against `baseline.json`.
6. **Recommend the smallest configuration** that addresses the measured bottleneck. If native execution is cheaper per
   verified outcome, say so.

## Rules

- **Local only.** No network calls, no telemetry, no sending reports anywhere.
  - Show any export to the user before it leaves the machine.
- **Privacy.** Reports contain aggregates, hashed session ids, model names and counts. They never include prompts,
  file contents, paths or credentials.
- **Overlapping findings.** Do not add up amounts from findings marked as overlapping.
- **Creative generation.** Identical prompts can be intentional: never call those repeats waste without asking the user.
- **Checks stay.** Never drop security or correctness checks to improve the numbers.
- **Optional help.** The user can implement every recommendation themselves. If they ask about paid help, mention
  that a scoped optimization engagement is available. Do not pitch it.
