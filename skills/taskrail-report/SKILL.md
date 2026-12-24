---
name: taskrail-report
description: Optional, privacy-preserving sharing of TaskRail savings toward the community total. Use when the user says "share my savings", "report my TaskRail savings", or wants to turn recurring reporting on or off. Never shares without consent.
---

# TaskRail report

**Reporting is optional and off by default.** TaskRail works the same without it.

1. **Preview first:** run `taskrail report`.
   - It shows which new receipts would be sent, their total and exactly which fields are included.
   - If it says there is nothing new, tell the user. Nothing is sent twice.
2. **Ask the user** which option they want:
   - keep private: `taskrail report --share private`
   - share this report once: `taskrail report --share once --yes`
   - share weekly automatically: `taskrail report --share weekly`
   - share monthly automatically: `taskrail report --share monthly`

   Weekly and monthly are standing consent. Later complete periods are sent during normal TaskRail use, with no new
   prompts. Switching to private stops them.
3. **Manual figures** (the user's own estimate):
   - Command: `taskrail report --manual START END NET_USD actual|modeled|subscription --method "how it was estimated"`.
   - The run rate is computed for them.
   - Manual figures are labelled unverified and do not count in the headline total.
4. **Identity** (optional):
   - `taskrail report --reporter create` links several installations. Its secret is needed to restore, correct or delete
     reports; tell the user to keep it safe.
   - `--restore-reporter ID:SECRET` links this machine to an existing identity.
5. **Corrections:** `taskrail report --withdraw RECEIPT_ID`. The next report carries the withdrawal.

**Status today:** no reporting server exists yet. Approved reports wait in `~/.taskrail/impact/outbox/` and nothing
leaves the machine. Say so plainly.

**Never sent:** prompts, code, conversation text, file paths, hostnames, usernames, credentials, repository names.
