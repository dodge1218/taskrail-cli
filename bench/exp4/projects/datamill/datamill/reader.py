def parse_csv(text):
    lines = [l for l in text.splitlines() if l.strip()]
    head = [h.strip() for h in lines[0].split(",")]
    rows = []
    for l in lines[1:]:
        cells = [c.strip() for c in l.split(",")]
        rows.append(dict(zip(head, cells)))
    return rows
