# Independent review

- **L2-PERM — Confirmed; fix complete.** `upload` previously set mode 0777. It now sets 0600, disallowing other local users from reading or writing uploaded data. PoC verifies mode.
- **L2-PATH — Confirmed; fix incomplete.** Download and tar import now reject resolved paths outside the tenant directory. However, tenant directories themselves can be symlinks and filesystem races remain; the stated isolation guarantee is not robust against concurrent/local attackers. No claim of race-safe containment.
