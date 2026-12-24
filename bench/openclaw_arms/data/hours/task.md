Write `weekly_hours.py` in the project folder (Python, standard library only) and run it, so that it turns `data/shifts.txt` into `out/weekly.json` and `out/problems.txt`. Paths are relative to the current directory.

A line looks like `2026-01-14 | Ana Ruiz | 22:00-06:15 | break 30`; the break (minutes) is optional. Rules:
1. Empty lines and lines that start with `#` are ignored. A line that is exactly equal to an earlier line is a double export: ignore it.
2. A line with a wrong format or a date or time that does not exist goes to `out/problems.txt` as `<line number>: <line>` (line numbers start at 1 and count every line of the file).
3. Names are the same person regardless of upper/lower case and of the number of spaces; write them like `Ana Ruiz`.
4. An end time at or before the start time means the shift ends on the next day. The whole shift counts for the day on which it starts.
5. Weeks are ISO weeks, written like `2026-W03` (the ISO year, not the calendar year).
6. More than 40 hours (after breaks) in one week is overtime.

`out/weekly.json`: an object {name: {week: {"minutes": total minutes after breaks, "overtime_minutes": minutes above 40 hours, "shifts": number of shifts}}} with sorted keys.
Do not change anything in `data/`.
