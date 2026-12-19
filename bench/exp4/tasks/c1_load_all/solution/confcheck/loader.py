import json
import pathlib


def load(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


def load_all(directory):
    return {p.stem: load(p) for p in sorted(pathlib.Path(directory).glob("*.json"))}
