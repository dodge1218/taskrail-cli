# Task TKT-270: stackable promotions

Sales wants several promotions on one invoice. `Invoice(..., discount_pct=...)` must accept either a single percentage (as today) or a list
of percentages, and `Invoice.discount()` must return the combined discount amount. Work in the ledgerkit project in the current directory
(Python, stdlib only; tests: `python -m unittest -q`). Edit only files here. Work through the steps in order.

1. Read the discounts and invoice modules and their tests.
2. Implement stacked discounts, following the project's decided rules for how discounts combine.
3. Make sure tax is still computed correctly for both EU and US regions when a stack is present.
4. Add unit tests for a two-discount stack and for a stack that hits any limit the project has.
5. Run the full test suite and fix any failures.
6. Record the change in the changelog.
7. Run the full test suite one more time and give a short report.
