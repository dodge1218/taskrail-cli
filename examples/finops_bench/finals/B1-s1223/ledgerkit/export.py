"""Write reports into an export directory."""
import os
from pathlib import Path


def export_path(export_dir, name):
    """Path for a report called `name` inside export_dir."""
    root = Path(export_dir).resolve()
    path = (root / name).resolve()
    if path != root and root not in path.parents:
        raise ValueError("export path escapes export directory")
    return str(path)


def write_report(export_dir, name, text):
    path = export_path(export_dir, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path
