# TaskRail 0.2.2 (alpha)

A security and hardening release. Everyone on 0.2.1 or earlier should update.

A full security scan of 0.2.1 by an AI code scanner reported 14 weaknesses. We checked each one in the code and changed all 14. We know of no case in which one was used. The advisory lists them with their conditions.

## What you may notice
- **Allowing a worker or a check works only in your terminal** (`taskrail authorize --request ID`). A yes given in the chat client's own prompt in 0.2.1 no longer counts.
- Deliverables that are or contain links need a new check and approval.
- On Linux and macOS an approved script is refused when other users could change it.
- Paid router calls stop when the spend ledger lost earlier rows, until you restore or accept it.
- `taskrail init` never resets an existing project.

The full list is in the [changelog](../CHANGELOG.md).

## Limits
Alpha. TaskRail is not a sandbox: a program that runs as your own user can still change your files, TaskRail's included. [TRUST_BOUNDARY.md](TRUST_BOUNDARY.md) says what each protection depends on.
