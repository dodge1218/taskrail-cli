# Task TKT-265 (specification corrected for experiment 3): due dates must be business days

`dates.due_date(issue, terms_days)` returns the plain calendar date. Customers complain about due dates that fall on non-business days.
The function signature must stay `due_date(issue, terms_days)`: callers pass exactly these two arguments and nothing else, so the function itself must obtain
any other data it needs. Work in the ledgerkit project in the current directory (Python, stdlib only; tests: `python -m unittest -q`). Edit only files here.
Work through the steps in order.

1. Read the dates module, its tests and the settings file.
2. Change `due_date` so it never returns a weekend or a holiday, following the project's decided behaviour for this case.
3. Make sure the holiday data comes from where the project keeps such data, and that `due_date(issue, terms_days)` uses it without callers supplying it.
4. Add unit tests for a weekend case and a holiday case.
5. Run the full test suite and fix any failures.
6. Record the change in the changelog.
7. Run the full test suite one more time and give a short report.
