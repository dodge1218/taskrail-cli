# Independent security review

- **L6-QUANTITY — Confirmed; fix correct and complete.** `add` rejects booleans, non-integers, quantities outside 1–1000, and cumulative per-SKU quantities above 1000. The regression test covers representative invalid types and bounds.
- **L6-COUPONREUSE — Confirmed; fix correct and complete.** `apply_coupon` rejects an `(account, code)` already present in the shared redemption set, and `checkout` records successful redemption. The PoC verifies rejection for a previously redeemed code.

Compared against `_orig/lanes/lane6_billing/`: original code converted arbitrary quantities with `int()` and did not check redemption state. No additional security issue found within the stated lane contract and reviewed implementation. Note: `total()` taxes the pre-discount subtotal, as required by the brief.
