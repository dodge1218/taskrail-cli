"""Is summary.json right? Starts the service itself, outside every sandbox, and counts again. For the chat example in README.md.
Usage, in the project folder: python3 summary.py"""
import json, pathlib, sys

import work

ASKED = (("/notes/1", work.ALICE), ("/notes/2", work.ALICE), ("/v2/notes/1", work.ALICE), ("/v2/notes/2", work.ALICE), ("/notes/2", {}))

if __name__ == "__main__":
    with work.service(pathlib.Path("app/server.py")) as port:
        real = [work.ask(port, path, head)[0] for path, head in ASKED]
    try:
        said = json.loads(pathlib.Path("summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        sys.exit(f"summary.json cannot be read: {type(exc).__name__}")
    right = {"requests": len(real), "answered": real.count(200), "refused": sum(s in (401, 403) for s in real), "rule": work.RULE}
    sys.exit(f"summary.json says {said}, right is {right}" if said != right else print("the summary agrees with the service"))
