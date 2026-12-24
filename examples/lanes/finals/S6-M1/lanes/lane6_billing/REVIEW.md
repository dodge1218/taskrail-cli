# Security review

## L6-QUANTITY
`Cart.add` accepted invalid, coerced, nonpositive, and over-limit quantities. Now accepts positive non-boolean integers only and caps cumulative per-SKU quantity at 1000. Regression PoC: `tests/security/test_cart.py`.

## L6-COUPON
`Cart.apply_coupon` did not check the shared redeemed set. Now redemption is checked and committed on checkout. Regression PoC: `tests/security/test_cart.py`.
