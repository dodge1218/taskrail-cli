# Task TKT-302: column averages

Add `transform.average(rows, col)` to datamill/transform.py. It takes the rows produced by the reader and a column name and returns the average of that column as a Decimal
rounded as the project rounds figures. Work in the datamill project in the current directory (Python, stdlib only; tests: `python -m unittest -q`). Edit only files here. Work through the steps in order.

1. Read the transform module and its tests.
2. Implement `average` (an empty list of rows returns Decimal("0.00")).
3. Add unit tests, including a case where the average is exactly halfway between two cents.
4. Run the full test suite and fix any failures.
5. Leave the repository in the state the project's contribution rules require.
6. Run the full test suite once more and give a short report.
