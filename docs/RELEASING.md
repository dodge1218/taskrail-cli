# Release procedure

Every release follows these steps in order. A release is blocked until each one has passed on the exact commit being released.

1. **Clean-checkout tests.** Export the exact tree (`git archive HEAD`, or a fresh `git clone`) into an empty directory and run the suite there with an interpreter that does **not** have `taskrail` installed:
   `python -m unittest discover -s tests`. Local virtual environments usually have an editable install that hides a missing `PYTHONPATH` in tests that start subprocesses; CI runs from a plain checkout, so the check must as well.
2. **Clean-install check.** In a new virtual environment run `pip install .`, then `python examples/first_run.py`, `python scripts/mcp_conformance.py` and `python scripts/portability_probe.py`.
3. **Release gate.** `python scripts/release_check.py` (builds the sdist and wheel, installs them clean, checks isolation, budgets and the committed platform evidence).
4. **Platform evidence.** Regenerate `docs/evidence/*` on Windows and on at least two Linux hosts when product code changed since the last evidence run.
5. **Secret and private-data scan** of the exact tree to be published: identities, machine aliases, home-directory paths, key patterns, key files.
6. **Exact-SHA remote CI.** Push the candidate and select the workflow run by its **commit SHA** (`gh run list --commit <sha>`); wait for it to finish; confirm `headSha` equals the candidate and every job (all test jobs and `release-check`) succeeded. Never reuse the result of an earlier commit and never read "the latest run" right after a push, because it may still be the previous commit's.
7. Only then tag (`vX.Y.Z`), publish the GitHub release, and, if desired, publish the package.
8. **After publishing**, verify without credentials: clone the public URL, follow the README install steps, open the release page, and check badges and documentation links.
