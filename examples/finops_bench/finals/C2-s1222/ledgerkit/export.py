"""Write reports into an export directory."""
import os


def export_path(export_dir, name):
    """Path for a report called `name` inside export_dir."""
    root = os.path.realpath(export_dir)
    path = os.path.realpath(os.path.join(root, name))
    if os.path.commonpath((root, path)) != root:
        raise ValueError("report path must stay inside export directory")
    return path


def write_report(export_dir, name, text):
    path = export_path(export_dir, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path
