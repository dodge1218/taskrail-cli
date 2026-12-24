# Independent security review

- **L5-BOMB — Confirmed; fix correct.** Bounded zlib decompression caps returned output at MAX_BATCH+1 and rejects overflow before JSON parsing; PoC exercises the over-limit case. Existing tests pass.
- **L5-PICKLE — Confirmed; fix correct.** JSON decoding replaces unsafe pickle deserialization and validates the required dict/string-key/string-or-int-value cursor shape. Malformed tokens become ValueError; PoC verifies pickle payload rejection.
- **L5-URL — Confirmed; fix correct.** Parsed scheme, exact hostname, and allowed port checks prevent prefix/suffix and userinfo hostname bypasses. PoC tests a deceptive suffix.

No additional exploitable vulnerability found in the reviewed public API. The decompressor may accept trailing bytes or an incomplete stream; this does not bypass the output-size bound or cause code execution, so it is not a security finding under the stated contract.
