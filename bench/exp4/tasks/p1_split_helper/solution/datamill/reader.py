def _split(line):
    return [c.strip() for c in line.split(",")]


def parse_csv(text):
    lines = [l for l in text.splitlines() if l.strip()]
    head = _split(lines[0])
    return [dict(zip(head, _split(l))) for l in lines[1:]]
