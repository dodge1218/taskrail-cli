def to_table(rows, cols):
    out = [" | ".join(cols)]
    for r in rows:
        out.append(" | ".join(str(r[c]) for c in cols))
    return "\n".join(out)
