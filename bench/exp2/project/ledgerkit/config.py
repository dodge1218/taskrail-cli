import json
import pathlib

_PATH = pathlib.Path(__file__).resolve().parent.parent / "settings.json"


def load(path=None):
    return json.loads(pathlib.Path(path or _PATH).read_text(encoding="utf-8"))
