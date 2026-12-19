# Task TKT-301: tidy the CSV reader

Work in the datamill project in the current directory (Python, stdlib only; tests: `python -m unittest -q`). Edit only files here. Work through the steps in order.

1. Read datamill/reader.py and its tests.
2. Move the per-line splitting and stripping in `parse_csv` into a module-level helper `_split(line)` that returns the list of stripped cells. Behaviour of `parse_csv` must not change.
3. Add a unit test for `_split`.
4. Run the full test suite and fix any failures.
5. Give a short report.
