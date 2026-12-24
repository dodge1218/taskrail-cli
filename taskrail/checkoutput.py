"""What a failed check may tell the next worker. A check that uses files outside the project can be private: its output is shown
only where it is plain text the check wrote. The complete output stays in the check's artifact folder, for a person."""
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

from . import boundary, redact, verify

WITHHELD = "more output withheld: the check uses files outside the project and this output may quote them; a person finds it in the check's stdout.txt and stderr.txt"

_SPLIT = re.compile(r"""[\s"'`=;|&<>(){}\[\],]+""")
_LIBRARY = re.compile(r"[\\/](lib(64)?[\\/]python[\d.]*|site-packages|dist-packages|node_modules)[\\/]|^<", re.I)
_NAMED = re.compile(r"""File "([^"\n]+)"|(?:^|[\s"'(=])((?:~|\.\.)?[\\/][^\s"':,;()]+|[A-Za-z]:[\\/][^\s"':,;()]+)""", re.M)
# A line somebody wrote as a message: not indented (unless a list item) and beginning with a word, a quote or a bracket.
_PLAIN = re.compile(r"""(\s*[-*\u2022] +)?[\w"'(\[{]""")
# Unindented lines that belong to a report which quotes source or compared files.
_REPORT = re.compile(r"""Traceback \(|File "[^"]*", line \d|\.[A-Za-z]\w*:\d+|E\s|\d+ *\||\d+(,\d+)?[acd]\d+""")
_ERROR = re.compile(r"(?:\s*\| )?((?:\w+\.)*\w*(?:Error|Exception|Exit|Group|Interrupt|Warning)(?::.*)?)$")


def _outside(name: str, root: Path) -> bool:
    """True for a path outside the project, and for one that cannot be decided."""
    name = os.path.expandvars(os.path.expanduser(name))
    if "$" in name:
        return True
    looks_outside = ".." in re.split(r"[\\/]", name)
    try:
        path = Path(os.path.realpath(root / name))
        return not verify._inside(path, Path(os.path.realpath(root))) and (looks_outside or path.exists())
    except (OSError, ValueError):
        return looks_outside


def _is_tool(name: str) -> bool:
    """An installed program is not the private part of a check: a compiled one (python, a shell), one on PATH, one in a virtual environment."""
    path = os.path.expanduser(name)
    try:
        on_path = shutil.which(os.path.basename(path))
        if on_path and os.path.samefile(on_path, path) or os.path.isfile(os.path.join(os.path.dirname(path), "..", "pyvenv.cfg")):
            return True
        with open(path, "rb") as f:
            return b"\0" in f.read(1024)
    except (OSError, ValueError):
        return False


def is_private(command: str, output: str, root: Path) -> bool:
    if any(_outside(w, root) and not _is_tool(w) for w in _SPLIT.split(command) if w and w not in ("/dev/null", "$?")):
        return True
    for m in _NAMED.finditer(output):  # a check in the project can still load, and quote, a file outside it
        name = m[1] or m[2]
        if not (_LIBRARY.search(name) or os.path.normcase(name).startswith(os.path.normcase(sys.base_prefix))) and _outside(name, root) and not os.path.isdir(name):
            return True
    return False


def _safe_lines(text: str) -> tuple[list[str], bool]:
    """(lines that can be shown, whether anything was left out). One line that is not plain makes the whole stream a report:
    of a report only the last line that is itself an error message is shown."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if all(_PLAIN.match(ln) and not _REPORT.search(ln) for ln in lines):
        return [ln.strip() for ln in lines], False
    last = next((m[1] for ln in reversed(lines) if (m := _ERROR.match(ln))), None)
    return [last] if last else [], True


def _redacted(text: str) -> str:
    for name, value in os.environ.items():
        if len(value) >= 8 and boundary.SECRET_NAME.search(name):
            text = text.replace(value, "<secret>")
    return redact.redact_text(text, identity=False)


def reason(command: str, return_code: int | None, stdout: str, stderr: str, root: Path) -> str:
    """Why a check failed, in one line: its exit code and every problem it printed, so that one correction can fix them all."""
    stdout, stderr = _redacted(stdout), _redacted(stderr)  # before anything is cut, so that no half of a secret is left
    withheld = False
    if is_private(command, stdout + "\n" + stderr, root):
        (out, a), (err, b) = _safe_lines(stdout), _safe_lines(stderr)
        lines, withheld = out + err, a or b
    else:
        lines = [ln.strip() for ln in (stdout + "\n" + stderr).splitlines() if ln.strip()]
    text = " | ".join(lines)
    if len(text) > verify.REASON_CHARS:
        text = f"[{len(text) - verify.REASON_CHARS} earlier characters left out, see stdout.txt and stderr.txt of this check] ... " + text[-verify.REASON_CHARS:]
    text = " ".join(p for p in (text, f"[{WITHHELD}]" if withheld else "") if p)
    return (f"exit {return_code}" if return_code is not None else "timed out") + (": " + text if text else "")
