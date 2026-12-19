def format_money(cents):
    """Format an integer number of cents as dollars, e.g. 123456 -> '$1,234.56'."""
    return f"${cents / 100:,.2f}"
