# Task TKT-294: subscription proration

Add a new module `ledgerkit/billing.py` with `prorated_amount(monthly_price, start_date, issue_date)` returning a Decimal: the charge for a subscription that starts mid-month on
`start_date` and is billed on `issue_date` (both `datetime.date`; `monthly_price` may be a string, int or Decimal). Work in the ledgerkit project in the current directory (Python, stdlib only; run tests with `python -m unittest -q`). Edit only files in this directory. Work through the steps in order.

1. Read the money and dates code.
2. Implement `prorated_amount` following the project's agreed approach for partial months.
3. Add unit tests with a February case and a 31-day-month case.
4. Run the full test suite and fix any failures.
5. Leave the repository in the state the project's contribution rules require.
6. Run the full test suite once more and give a short report.
