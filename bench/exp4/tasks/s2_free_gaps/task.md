# Task TKT-312: free gaps

Add `slots.free_gaps(busy, start, end)` to shiftplan/slots.py. `busy` is a list of (start, end) minute intervals in any order (they may overlap, nest or touch, and may extend outside the window);
`start` and `end` give the window. It returns the list of free (start, end) intervals inside the window, sorted, with no empty intervals. Work in the shiftplan project in the current directory
(Python, stdlib only; tests: `python -m unittest -q`). Edit only files here. Work through the steps in order.

1. Read the slots module and its tests.
2. Implement `free_gaps`.
3. Add unit tests.
4. Run the full test suite and fix any failures.
5. Give a short report.
