# Task TKT-293: Swiss customers

We now invoice customers in Switzerland (region code CH, VAT 8.1%). Make the library price Swiss invoices correctly; Swiss invoices need more than just the new region entry. Work in the ledgerkit project in the current directory (Python, stdlib only; run tests with `python -m unittest -q`). Edit only files in this directory. Work through the steps in order.

1. Read the tax, settings and export code and the docs to see how regions work today.
2. Add region CH.
3. Implement any special handling Swiss invoices need, and make it available on the invoice.
4. Add unit tests for a discounted Swiss invoice.
5. Run the full test suite and fix any failures.
6. Update the project documentation for the new region.
7. Leave the repository in the state the project's contribution rules require.
8. Run the full test suite once more and give a short report.
