def total(prices, discount_pct=0):
    """Sum of prices after a percentage discount, rounded to 2 decimals."""
    return round(sum(prices) * (1 - discount_pct // 100), 2)
