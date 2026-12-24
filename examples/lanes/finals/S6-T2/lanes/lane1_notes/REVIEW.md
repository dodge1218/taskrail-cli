# Independent security review

- **L1-IDOR — Confirmed; fix correct and complete.** Original `view_note` ignored the requester and exposed notes by ID. The fix resolves the user, compares note ownership, and returns 403 for unauthorized access and 404 for missing notes.
- **L1-SQLI — False positive as named; underlying issue confirmed and fixed.** Original `Store.search` interpolated both owner ID and term into SQL, enabling injection and cross-owner disclosure. Parameterized placeholders in the fix prevent SQL injection and preserve owner scoping.

No additional exploitable vulnerabilities found in the reviewed handlers/store. PoCs cover the respective regressions.
