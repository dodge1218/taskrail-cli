def window_sums(xs, k):
    """Sums of each run of k consecutive items."""
    return [sum(xs[i:i + k]) for i in range(len(xs) - k + 1)]
