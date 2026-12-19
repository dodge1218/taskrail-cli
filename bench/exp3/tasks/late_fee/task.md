# Task TKT-290: overdue charges

Customers who pay late should be charged an overdue charge. Add `Invoice.late_fee(days_late)` to ledgerkit/invoice.py: it takes a non-negative integer number of days
past the due date and returns the charge as a Decimal. Work in the ledgerkit project in the current directory (Python, stdlib only; run tests with `python -m unittest -q`). Edit only files in this directory. Work through the steps in order.

1. Look at how invoices, totals and money are handled in the library.
2. Work out what the business agreed for the overdue charge and implement `late_fee`.
3. Add unit tests, including a very late payment.
4. Run the full test suite and fix any failures.
5. Leave the repository in the state the project's contribution rules require.
6. Run the full test suite once more and give a short report.
