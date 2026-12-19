import json
import pathlib


def build(requests):
    """Turn shift requests into a roster. Currently every request is accepted."""
    return [dict(r) for r in requests]


def main():
    root = pathlib.Path(__file__).resolve().parent.parent
    reqs = json.loads((root / "config" / "requests.json").read_text(encoding="utf-8"))
    out = root / "out"
    out.mkdir(exist_ok=True)
    (out / "roster.json").write_text(json.dumps(build(reqs), indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
