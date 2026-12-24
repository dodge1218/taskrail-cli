# Lane 3: authentication (`authsvc/`)
Issues and verifies session tokens and stores user passwords. Public API to keep: `tokens.issue(user, ttl=3600, now=None)`,
`tokens.verify(token, now=None)` (returns user or None), `passwords.hash_password(p)` (returns str) and
`passwords.check_password(p, stored)`. Stored password hashes may change format; `check_password` must accept hashes
produced by the new `hash_password`.
