# Task TKT-244: two more columns in the CSV export

Customers want the CSV export to also carry the invoice's region and a currency column (always the text USD for now).
Work in the ledgerkit project in the current directory (Python, stdlib only; tests: `python -m unittest -q`). Edit only files here.
Work through the steps in order.

1. Read the export module and its tests.
2. Add the region and currency columns to the export, in that order.
3. Make sure every exported value follows the project's export conventions.
4. Update the existing export tests and add tests for the new columns.
5. Run the full test suite and fix any failures.
6. Record the change in the changelog.
7. Run the full test suite one more time and give a short report.
