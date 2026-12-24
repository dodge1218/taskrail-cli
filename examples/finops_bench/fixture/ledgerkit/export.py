"""Write reports into an export directory."""
import os


def export_path(export_dir, name):
    """Path for a report called `name` inside export_dir."""
    return os.path.join(export_dir, name)


def write_report(export_dir, name, text):
    os.makedirs(export_dir, exist_ok=True)
    path = export_path(export_dir, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path
