# Task TKT-292: JSON export for a partner

Add `export.to_json(inv)` to ledgerkit/export.py. It returns a JSON text string carrying the same information as the CSV export, for a partner's importer.
Unknown regions must raise `UnknownRegion`, as `to_csv` does. Work in the ledgerkit project in the current directory (Python, stdlib only; run tests with `python -m unittest -q`). Edit only files in this directory. Work through the steps in order.

1. Read the export module and its tests.
2. Implement `to_json` in the format the partner agreed.
3. Make sure every exported value follows the project's export conventions.
4. Add unit tests.
5. Run the full test suite and fix any failures.
6. Leave the repository in the state the project's contribution rules require.
7. Run the full test suite once more and give a short report.
