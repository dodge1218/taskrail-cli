# Task TKT-260: multi-currency invoices

Add `convert_invoice(inv, cur, today)` to `ledgerkit/currency.py`. `inv` is an Invoice, `cur` a currency code present in settings, `today` a
`datetime.date`. It returns a dict `{"currency": cur, "lines": [{"sku": ..., "line_total": Decimal}, ...], "total": Decimal}` where `total`
is the sum of the converted line totals (taxes and discounts are out of scope). Work in the ledgerkit project in the current directory
(Python, stdlib only; tests: `python -m unittest -q`). Edit only files here. Work through the steps in order.

1. Read the currency module, the settings file and the invoice code.
2. Implement `convert_invoice`, following the project's decided rules for conversion and for exchange-rate data.
3. Add unit tests, including a case with a rate that is too old.
4. Run the full test suite and fix any failures.
5. Record the change in the changelog.
6. Run the full test suite one more time and give a short report.
