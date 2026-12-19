import json
import pathlib


def load(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
