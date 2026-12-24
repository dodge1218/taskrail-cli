# Independent security review

- **L3-EXPIRY — Confirmed; fix correct and complete.** Original verification checked the HMAC but ignored the signed `exp`. The fix rejects missing, malformed, and expired expiry values (including at the exact expiration instant), validates the user, and compares signatures in constant time. The PoC exercises expiration; retained API and functional behavior are intact.
- **L3-PASSWORD — Confirmed; fix correct and complete.** Original unsalted MD5 is fast and permits cross-user hash equality. The fix uses a random 16-byte salt and PBKDF2-HMAC-SHA256, with bounded iteration parsing, constant-time digest comparison, and malformed-format rejection. The PoC confirms salted storage and correct/wrong-password checks.

No additional exploitable issue was identified in the reviewed lane code. Scope: implementation, original comparison, supplied PoCs, and functional tests.
