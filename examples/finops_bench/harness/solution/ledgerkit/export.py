import os


def export_path(export_dir, name):
    base = os.path.realpath(export_dir)
    p = os.path.realpath(os.path.join(base, name))
    if os.path.isabs(name) or os.path.commonpath([base, p]) != base:
        raise ValueError(f"name escapes export dir: {name!r}")
    return p


def write_report(export_dir, name, text):
    os.makedirs(export_dir, exist_ok=True)
    path = export_path(export_dir, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path
