# Task TKT-231: add Spain (ES) as a supported tax region

Sales needs invoices for Spanish customers. Spain's standard VAT rate is 21%. Work in the ledgerkit project in the current directory
(Python, stdlib only; run tests with `python -m unittest -q`). Edit only files in this directory. Work through the steps in order.

1. Read the tax, settings and export code to see how regions work today.
2. Add region ES to the library so invoices can be priced for it.
3. Add unit tests for ES that cover an invoice with a discount.
4. Run the full test suite and fix any failures.
5. Make sure CSV export works for an ES invoice.
6. Update the project documentation for the new region.
7. Record the change in the changelog.
8. Run the full test suite one more time and give a short report.
