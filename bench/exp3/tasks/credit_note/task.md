# Task TKT-291: reversing an invoice

Add `Invoice.credit_note()` to ledgerkit/invoice.py. It returns a new Invoice that exactly reverses this one (negative quantities on the same lines, same region and discount), so that
its `total()` equals minus the original invoice's `total()`. Work in the ledgerkit project in the current directory (Python, stdlib only; run tests with `python -m unittest -q`). Edit only files in this directory. Work through the steps in order.

1. Read the invoice and tax code.
2. Implement `credit_note`.
3. Think about everything that could make a credit note's amounts differ from the original invoice's, and make sure none of it can.
4. Add unit tests.
5. Run the full test suite and fix any failures.
6. Leave the repository in the state the project's contribution rules require.
7. Run the full test suite once more and give a short report.
