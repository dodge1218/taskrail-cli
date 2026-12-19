def parse_kv(text):
    out = {}
    for line in text.splitlines():
        k, v = line.split("=")
        out[k] = v
    return out
