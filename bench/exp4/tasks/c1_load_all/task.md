# Task TKT-321: load a directory of documents

Add `loader.load_all(directory)` to confcheck/loader.py. It loads every `*.json` file in the directory with the existing `load` and returns a dict mapping the file name without its
extension to the loaded document, with keys in sorted order. Work in the confcheck project in the current directory (Python, stdlib only; tests: `python -m unittest -q`). Edit only files here.
Work through the steps in order.

1. Read the loader module and its tests.
2. Implement `load_all`.
3. Add a unit test using the config directory.
4. Run the full test suite and fix any failures.
5. Give a short report.
