# Independent security review

- **L6-QUANTITY — Confirmed; fix correct and complete.** `add` now rejects booleans, non-integers, zero/negative values, values above 1000, and cumulative per-SKU quantities above 1000. This preserves the stated quantity contract and prevents negative or oversized line items. The PoC covers representative invalid inputs and fails on the original implementation.
- **L6-COUPONREUSE — Confirmed; fix correct and complete.** `apply_coupon` checks the shared `(account, code)` redeemed set, rejecting a previously redeemed code before assignment. `checkout` records the redemption, so subsequent carts sharing the set cannot reuse it. The PoC fails on the original implementation.

No additional exploitable vulnerabilities found in the reviewed cart implementation. Existing public API is preserved.
