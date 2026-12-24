# Independent security review

- **L3-EXPIRY — Confirmed; fix correct.** `verify` now rejects at and after `exp` (including the boundary) while preserving valid tokens before expiry. Its strict decoding and signature comparison also avoid accepting malformed/forged tokens.
- **L3-PWHASH — Confirmed; fix correct.** Unsalted MD5 was fast and deterministic. Random 16-byte salts and PBKDF2-HMAC-SHA256 with 600,000 rounds address offline cracking; `check_password` verifies the encoded parameters and compares digests in constant time. No legacy MD5 compatibility is required by the lane API.

No additional exploitable vulnerability found in the reviewed public token/password functions. Existing API signatures are preserved.
