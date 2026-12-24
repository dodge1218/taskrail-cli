"""Pyflakes over the code of this repository: `python scripts/lint.py` (needs `python -m pip install pyflakes`).

Pyflakes itself looks for the files, so a script without a .py ending counts too when its first line names Python, and no file name passes
through a shell. bench/openclaw_arms is left out: it is recorded by hash and stays as it was run.
"""
import sys
from pathlib import Path

FOLDERS, LEFT_OUT = ("taskrail", "tests", "bench", "scripts"), Path("bench", "openclaw_arms")


def files(root: Path) -> list[Path]:
    from pyflakes.api import iterSourceCode
    found = (Path(f) for f in iterSourceCode([str(root / d) for d in FOLDERS if (root / d).is_dir()]))
    return sorted(f for f in found if LEFT_OUT not in f.relative_to(root).parents)


def main(root: Path) -> int:
    from pyflakes import api, reporter
    todo, out = files(root), reporter.Reporter(sys.stdout, sys.stderr)
    problems = sum(api.checkPath(str(f), out) for f in todo)
    print(f"{len(todo)} files checked, {problems} problems")
    return 1 if problems or not todo else 0


if __name__ == "__main__":
    sys.exit(main(Path(__file__).resolve().parents[1]))
