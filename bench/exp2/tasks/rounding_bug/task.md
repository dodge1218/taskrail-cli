# Task TKT-252: invoice totals differ from customers' calculators

Customers report that invoice totals are sometimes a cent away from what they get adding up the printed line totals on a calculator.
Work in the ledgerkit project in the current directory (Python, stdlib only; tests: `python -m unittest -q`). Edit only files here.
Work through the steps in order. Whatever you decide about rounding must follow the project's own policy for money, not guesswork.

1. Read the money and invoice code and reproduce a case where the total is off by a cent (write the case down in your notes).
2. Find out what the project's policy for rounding money is and which parts of the code violate it.
3. Fix the code so every invoice follows the policy.
4. Add unit tests that would have caught this problem.
5. Run the full test suite and fix any failures.
6. Record the change in the changelog.
7. Run the full test suite one more time and give a short report.
