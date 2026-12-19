def overlaps(a, b):
    """Half-open minute intervals (start, end)."""
    return a[0] < b[1] and b[0] < a[1]


def merge(slots):
    out = []
    for s in sorted(map(tuple, slots)):
        if out and s[0] <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], s[1]))
        else:
            out.append(s)
    return out
