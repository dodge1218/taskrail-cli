# Skill invocation tests (2026-12-21)

| Runtime | Method | Result |
|---|---|---|
| Claude Code 2.1.354 | the skills were copied to `<project>/.claude/skills/`; `claude -p "/taskrail-help" --model haiku` | **VERIFIED:** the skill loaded, ran `taskrail help` and summarized the installed version and commands (2 turns, about $0.01 list) |
| Claude Code 2.1.354 | `claude -p "How much has TaskRail saved me?" --model haiku` | **VERIFIED:** the natural-language request selected `taskrail-stats` and reported "no savings recorded; a baseline is needed" (4 turns, about $0.01 list) |
| Claude Code 2.1.357 | project skill, `claude -p "/taskrail <request>" --model sonnet` with the TaskRail MCP server | **VERIFIED:** a worker ran and the check passed in TaskRail (Windows; 2.1.353 on Linux) |
| Codex 0.179.0 | private `CODEX_HOME`; `codex debug prompt-input` | Skills in `$CODEX_HOME/skills/` and in `<project>/.agents/skills/` are listed to the model. Choosing a skill in a live run: **NOT VERIFIED** |
| OpenClaw | `~/.openclaw/workspace/skills/` | **NOT VERIFIED** |
| CLI | `taskrail help`, `stats`, `report`, `optimize` | **VERIFIED** by `tests/test_skillpack_sync.py` and `tests/test_impact.py` |

**Notes**
- Git Bash rewrites a leading `/name` argument into a Windows path. Run the test with `MSYS_NO_PATHCONV=1`, or from
  PowerShell.
- Bare `/stats`, `/report` and `/optimize` are not offered, because they could collide with built-in commands. The
  namespaced `/taskrail-*` names are used instead.
