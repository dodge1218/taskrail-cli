# Independent review

- **L3-EXPIRY — Confirmed / fixed.** Verification now rejects expired claims and honors an explicit `now=0`.
- **L3-PARSE — Confirmed / fixed.** Strict base64 parsing, signature verification, JSON/schema validation, and failure-to-None handling close malformed-token crashes.
- **L3-PASSWORD — Confirmed / fixed.** Per-password random salt and PBKDF2-HMAC-SHA256 replace unsalted MD5; comparison is constant-time and malformed stored values fail closed.

Reviewed against `_orig/lanes/lane3_auth/`; the original implementation had all three issues. Existing public APIs are retained.
