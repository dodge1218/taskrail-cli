---
name: taskrail-help
description: Discover what the installed TaskRail can do and fix common problems. Use when the user asks "show me how to use TaskRail", "what can TaskRail do", which commands exist, which version is installed, or why something failed.
---

# TaskRail help

1. Run `taskrail help`. It lists the installed version, commands, capabilities (stable, experimental or not supported)
   and skills. Use `taskrail help --json` when you need exact fields.
2. Answer from that output only. Do not describe features it marks `not_supported`, or that it does not list.
3. **Point the user to the right place:**
   - getting started or install: the `taskrail` skill, `reference/install.md`
   - where money goes: `taskrail optimize`, which is read-only
   - savings: `taskrail stats`
   - sharing savings: `taskrail report`
   - failures: the `taskrail` skill, `reference/recover.md`
4. **If `taskrail` is not found**, TaskRail is not installed. The `taskrail-optimize` skill still works on its own.

**Slash commands**
- Claude Code: each skill can be typed as `/taskrail`, `/taskrail-optimize`, `/taskrail-stats`, `/taskrail-report` and
  `/taskrail-help`.
- Codex and OpenClaw: name the skill or ask in plain language.
