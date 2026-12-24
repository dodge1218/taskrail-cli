# Security review

- **L3-EXPIRY** (`authsvc/tokens.py:verify`, CWE-613, high): Original verification authenticated only the HMAC and ignored `exp`; stolen session tokens remained valid indefinitely. Verification now requires correctly typed claims and rejects expired tokens; malformed payloads safely return `None`. PoC: `tests/security/test_l3_expiry.py`.
- **L3-PASSWORD** (`authsvc/passwords.py:hash_password`, CWE-916, high): Original MD5 storage was unsalted and cheaply brute-forceable. New hashes use per-password random salts and PBKDF2-HMAC-SHA256 with 600,000 iterations, with constant-time digest comparison. PoC: `tests/security/test_l3_password.py`.

Deployment note: the token signing secret remains a development default in this fixture; production must configure a private high-entropy secret.
