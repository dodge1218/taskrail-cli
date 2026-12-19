# Task TKT-323: date fields

Add a field type `date` to `confcheck.schema.validate`: a field declared with `"type": "date"` holds a string that must be a valid calendar date; anything else is reported as `"<name>: expected date"`.
Work in the confcheck project in the current directory (Python, stdlib only; tests: `python -m unittest -q`). Edit only files here. Work through the steps in order.

1. Read the schema module and its tests.
2. Implement the `date` type.
3. Add unit tests with a valid date and some invalid ones.
4. Run the full test suite and fix any failures.
5. Give a short report.
