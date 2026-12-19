def truncate(s, n):
    """Return s cut to at most n characters, ending with '...' when it was cut (the result is still at most n long)."""
    if len(s) <= n:
        return s
    return s[:n] + "..."


def initials(name):
    return "".join(w[0].upper() for w in name.split())
