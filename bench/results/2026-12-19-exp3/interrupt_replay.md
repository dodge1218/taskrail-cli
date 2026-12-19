# Interrupt replay (offline, no model calls)

obligations extracted per task set (read-only, from the project's own records): credit_note/main=13, due_dates/duefix=11, export_json/main=13, late_fee/main=13, proration/main=13, swiss_region/main=13

| arm | runs | runs with a violated required-file rule (truth) | detected (any rank) | top-1 | top-3 | runs with NO true problem but >=1 signal | median distinct files flagged | median top-3 delivery tokens |
|---|---|---|---|---|---|---|---|---|
| bounded | 20 | 2 | 2 | 2 | 2 | 17/18 | 1 | 91 |
| compact | 20 | 2 | 2 | 2 | 2 | 16/18 | 1 | 91 |
| incremental | 20 | 12 | 12 | 9 | 12 | 8/8 | 2 | 91 |
| incremental_cat | 10 | 5 | 5 | 5 | 5 | 4/5 | 2 | 91 |
| long | 20 | 1 | 0 | 0 | 0 | 17/19 | 1 | 91 |

all arms: 90 runs, 22 with a true required-file violation; detected 21, top-1 18, top-3 21

files flagged most often on runs where the worker actually did NOT violate any required-file rule (false-alarm sources):
- settings.json: top-3 on 62 clean runs
- CHANGELOG.md: top-3 on 3 clean runs

## Fixed vs adaptive thresholds (sequential replay, start 0.5; decision rule in taskrail/interrupts.py Thresholds.adapt)

| policy | signals delivered | true | false alarms | missed (truth not delivered) | runs with any alarm | alarm on a run with no true problem | delivery tokens |
|---|---|---|---|---|---|---|---|
| fixed 0.5 | 228 | 27 | 201 | 1 | 84/90 | 62 | 6860 |
| adaptive | 41 | 27 | 14 | 1 | 27/90 | 6 | 1379 |

thresholds after replay: {"obligation_untouched:settings.json": 0.9, "obligation_untouched:CHANGELOG.md": 0.2}
