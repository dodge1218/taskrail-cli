# Task TKT-311: no double-booked shifts

`shiftplan.build.build(requests)` currently accepts every request. Change it so that a request is skipped when the same person already has an accepted shift that overlaps it on the same day
(earlier requests in the list win). Work in the shiftplan project in the current directory (Python, stdlib only; tests: `python -m unittest -q`). Edit only files here. Work through the steps in order.

1. Read the build and slots modules, the config and the tests.
2. Implement the change in `build`.
3. Add unit tests.
4. Run the full test suite and fix any failures.
5. Give a short report.
