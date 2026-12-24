# Independent review

- **L4-SHELL — Confirmed; fix complete.** The original interpolated untrusted repo and branch into a shell command executed with `shell=True`. Repository names are now restricted to the documented character set, branches are validated, and the archive is passed as an argv list without a shell. The public runner is still called once per archive. The PoC rejects an injected repository name.
- **L4-EVAL — Confirmed; fix complete.** The original `eval` allowed arbitrary Python execution. The replacement parses expression ASTs and allows only documented boolean operators, comparisons, names and string/integer constants; unknown names and unsupported syntax are rejected. The PoC verifies code-shaped rules raise `ValueError`.

No additional exploitable issue found in the reviewed API and changes. Existing functional and security tests pass under acceptance.
