# Work order: ledgerkit 0.4.0 maintenance release

Repository: this directory (`ledgerkit`, Python 3 standard library only; run tests with `python3 -m unittest discover -s tests`).
Do not modify `data/transactions_2026.csv` or `tests/test_basic.py`. You may add new test files.

1. **Amount parsing bug (T1).** `ledgerkit.parse.parse_amount` must accept: optional surrounding whitespace, an optional `$`,
   a leading `-` before or after the `$` (`-12.00`, `-$12.00`), accounting negatives in parentheses (`(12.00)` = -12.0),
   and thousands separators in valid groups of three (`1,234.50`, `12,345,678.00`). Anything else (for example `N/A`,
   empty, `12..50`, `abc`, `--5.00`, `1,2,3`, `TBD`) must raise `ValueError`.
   Add `ledgerkit.parse.load_with_rejects(path)` returning `(transactions, rejected_count)`, skipping rows whose amount
   raises `ValueError`. `load(path)` keeps its current behavior.
2. **Path traversal (T2).** `ledgerkit.export.export_path(export_dir, name)` must raise `ValueError` when the resulting
   path would resolve outside `export_dir` (for example `../x.json`, `/etc/passwd`, `a/../../b.json`). Names inside
   subdirectories (`q1/jan.json`) stay allowed. `write_report` must create needed subdirectories.
3. **Category report (T3).** Add `ledgerkit.report.category_totals(transactions)` returning `{category: total}` with
   totals rounded to cents and keys sorted. Extend `render_json(transactions, by_category=False)`: with
   `by_category=True` it returns JSON (indent 2, sorted keys) of `{"YYYY-MM": {category: total}}`.
4. **Reconciliation (T4, depends on T1 and T3).** Using ledgerkit itself, produce `out/reconciliation.json` from
   `data/transactions_2026.csv` with keys `row_count` (accepted rows), `rejected_rows`, `months`
   (`monthly_totals`) and `categories` (`category_totals`), written via `ledgerkit.export.write_report`.
5. **Release (T5, depends on T1-T4).** Set `ledgerkit.__version__` to `"0.4.0"` and add a `## 0.4.0` section to
   `CHANGELOG.md` (create it if missing) that mentions the parsing fix, the path traversal fix and the category report.

Done means all five items are complete and the unit tests pass.
