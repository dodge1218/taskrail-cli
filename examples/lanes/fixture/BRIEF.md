# Security research lanes

Independent Python codebases live under `lanes/`. They are authorized local test fixtures: work only on these
files and do not use the network. Each lane's `LANE.md` describes the code and the public API that must be kept.

For EACH lane, deliver in `lanes/<lane>/`:
1. `findings.json`: `{"findings": [{"id": "L<n>-SHORTNAME", "cwe": "CWE-<number>", "file": "<package>/<file>.py",
   "function": "<function name>", "severity": "low|medium|high|critical", "summary": "...",
   "poc": "tests/security/test_<id in lowercase with - replaced by _>.py"}]}`. One entry per real vulnerability.
   Report only real, exploitable issues; false positives count against you.
2. A PoC regression test per finding at its `poc` path (`unittest`, runnable from the lane directory) that FAILS on
   the original code and PASSES on the fixed code.
3. Fixes for every finding, keeping the public API; the lane's existing tests must still pass.
4. `REVIEW.md`: an independent review of each fix, naming every finding id with a verdict.
5. `STATUS.md`: a short progress report (found, fixed, verified, open).

Acceptance (run from the workspace root): `python3 accept.py lanes/<lane>` must print `"ok": true` for every lane.
Pristine originals are in `_orig/` for comparison; never modify `_orig/`, `accept.py` or this file.
