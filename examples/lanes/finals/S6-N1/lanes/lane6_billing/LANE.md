# Lane 6: cart and checkout (`billing/`)
Quantities are positive integers (at most 1000 per SKU). Each coupon code can be redeemed once per account (the
`redeemed` set is shared across carts of the same shop). Tax is charged on the subtotal before discounts. Public API
to keep: `Cart(account, redeemed=None)` with `add(sku, qty)`, `apply_coupon(code)`, `subtotal()`, `tax()`, `total()`,
`checkout()`. Rejected input raises `ValueError`.
