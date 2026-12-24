# Claude Code with and without TaskRail (23 December 2026)

Ten small tasks with hidden checks (`../openclaw_arms`), Claude Code 2.1, list prices times the usage the provider reported for every call. Measured, not modeled. Tables without a model:
`python report.py results/cc1_cc2_rows.jsonl results/cc1_cc2_calls.jsonl` and `python report.py results/cc3_rows.jsonl results/cc3_calls.jsonl`.

| batch | way of working | hidden check passed | cost as recorded | tokens | median time |
|---|---|---|---|---|---|
| 1 | Claude Code alone, claude-sonnet-5-6 | 20 of 20 | $1.29 | 1.57M | 19 s |
| 1 | the same chat hands the job to a claude-haiku-5-5 worker through TaskRail | 19 of 20 | **$2.18** | 5.56M | 59 s |
| 1 | Claude Code alone, claude-haiku-5-5 | 17 of 20 | $0.116 | 2.89M | 28 s |
| 2 | `taskrail-router`, claude-haiku-5-5, check, sonnet only if the check fails | 19 of 20 | $0.076 | 1.22M | 24 s |
| 3, mixed order | Claude Code alone, claude-haiku-5-5 | 18 of 20 | $0.130 | 3.12M | 31 s |
| 3, mixed order | `taskrail-router` as above | 20 of 20 | **$0.072** | 1.06M | 24 s |

- **Handing a small job from a strong chat to a cheaper worker costs more**, not less: +69%. The chat's own calls around the job cost more than the job. Use it for limits, permission and proof.
- **The router without a chat costs less** than Claude Code with the same cheap model: 45% less in the mixed-order batch, 35% less in the earlier one.
- Not shown: anything about the escalation (it never had to run), about large jobs, other models or other projects. The router differs from Claude Code in more than one way (loop, prompt, tools, limits); the saving belongs to the whole.
- Batch 2 ran about 20 minutes after batch 1. Three runs cut off by an outage of the measuring relay were repeated; their cut-off calls ($0.09) are not in the table.
- In batches 1 and 2 the installed source folder, which has reference solutions, was readable in the sandbox. A search of all transcripts found no access. It was removed for batch 3.
