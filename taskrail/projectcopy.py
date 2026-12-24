"""A private copy of the project for a worker that starts while another task's worker is using the project (taskrail/writers.py decides).

The copy holds every file as it is at that moment, except TaskRail's own state. When the worker has ended, only the task's declared files are
moved into the project, and only where the project still holds what was copied. All of it or nothing: what was replaced is kept until the end
and put back when any part fails, also after a kill (`undo`). Copies live in `.taskrail/copies/<run>/` and never outlive their run by more
than the next TaskRail command. The one exception: while a replaced file cannot be put back, the copy and its plan stay and it is tried again."""
from __future__ import annotations

import contextlib, json, os, re, shutil, stat, sys, time, unicodedata
from pathlib import Path
from typing import Any

from . import verify

MAX_FILES, MAX_MB = 10_000, 256  # TASKRAIL_COPY_MAX_FILES / TASKRAIL_COPY_MAX_MB; larger projects take turns
_NOISE = verify.UNBOUND_DIRS - {".git"}


class NoCopy(Exception):
    """Why a private copy is not possible or would not be private; the task then has to wait."""


def _limit(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name) or default))
    except ValueError:
        return default


def folder(state: Path, run_id: str) -> Path:
    return state / "copies" / run_id


def _scan(top: Path, max_files: float = float("inf"), max_bytes: float = float("inf"), strict: bool = True) -> dict[str, tuple]:
    """{relative path: (kind, size, mtime, ctime)} of everything outside `.taskrail`. A program can restore the first time but not the second
    (on Windows that one is the creation time)."""
    out: dict[str, tuple] = {}
    total, files, todo = 0, 0, [""]
    while todo:
        rel = todo.pop()
        try:
            entries = list(os.scandir(top / rel))
        except OSError as exc:
            if strict:
                raise NoCopy(f"{rel or '.'} cannot be read ({type(exc).__name__})")
            continue
        for e in entries:
            name = f"{rel}/{e.name}" if rel else e.name
            if name.lower() == ".taskrail":
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue  # it vanished meanwhile
            junction = getattr(st, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)
            if stat.S_ISLNK(st.st_mode):
                out[name] = ("link", os.readlink(e.path), 0, 0)
            elif stat.S_ISDIR(st.st_mode) and not junction:
                out[name] = ("dir", 0, 0, 0)
                todo.append(name)
            elif stat.S_ISREG(st.st_mode):
                out[name] = ("file", st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                files, total = files + 1, total + st.st_size
            elif strict:
                raise NoCopy(f"{name} is a special file (device, pipe, socket or junction)")
            if strict and (len(out) > max_files or total > max_bytes):
                raise NoCopy(f"the project is larger than {max_files} files or {int(max_bytes) >> 20} MiB (limits: TASKRAIL_COPY_MAX_FILES, TASKRAIL_COPY_MAX_MB)")
    return out


def _tops(declared: list[str]) -> list[str]:
    """Declared paths in one spelling, without those inside another."""
    out: list[str] = []
    for d in sorted({os.path.normpath(d).replace("\\", "/") for d in declared}):
        if not any(d.startswith(t + "/") for t in out):
            out.append(d)
    return out


def _straight(root: Path, d: str) -> bool:
    """The path leads to itself: no link on the way, not outside the project."""
    real = os.path.realpath(root)
    p = os.path.normpath(os.path.join(real, d))
    return os.path.normcase(os.path.realpath(p)) == os.path.normcase(p) and p != real and not os.path.islink(p)


def _spellings(root: Path) -> set[str]:
    p = str(root).replace("\\", "/")
    return {p.casefold(), os.path.realpath(root).replace("\\", "/").casefold()} | ({f"/{p[0]}{p[2:]}".casefold()} if p[1:2] == ":" else set())


def changed_since(root: Path, declared: list[str], found: dict[str, tuple], since: float) -> list[str]:
    """Declared outputs that were written after `since`, by the times of the files and folders."""
    out = []
    for d in _tops(declared):
        for name in found:
            if name == d or name.startswith(d + "/"):
                with contextlib.suppress(OSError):
                    st = os.lstat(root / name)
                    if max(st.st_mtime, st.st_ctime) >= since:
                        out.append(d)
                        break
    return out


def _repository(p: Path) -> bool:
    """As Git sees it: an empty `.git` folder is none."""
    g = p / ".git"
    try:
        return (g / "HEAD").exists() or g.is_file() and g.read_bytes()[:7] == b"gitdir:"
    except OSError:
        return True  # cannot be read: assume there is one


def _one_name_each(root: Path, declared: list[str], found: dict[str, tuple]) -> None:
    """On many file systems `Out` and `out` are one folder. Moves are planned by name, so every output must have exactly one."""
    tops = [(d, unicodedata.normalize("NFC", d).casefold()) for d in _tops(declared)]
    for d, low in tops:
        if any(e != d and (low == other or low.startswith(other + "/")) for e, other in tops):
            raise NoCopy(f"the declared output {d} overlaps with another one that is spelled differently")
        parts = d.split("/")
        for n in range(1, len(parts) + 1):
            if os.path.lexists(root / "/".join(parts[:n])) and "/".join(parts[:n]) not in found:
                raise NoCopy(f"the declared output {d} is spelled differently in the project")


def check(root: Path, declared: list[str], adapter: str | None, command: str | None) -> dict[str, tuple]:
    """What would be copied, or NoCopy. Reads only names and sizes."""
    if adapter == "openclaw" or command and re.search(r"(^|[\s\"'\\/])openclaw(\.\w+)?([\s\"']|$)", command):
        raise NoCopy("an OpenClaw agent works in its own configured workspace, not in the folder it is started in")
    text = (command or "").replace("\\", "/").casefold()
    if any(re.search(re.escape(s) + r"(?![\w.-])", text) for s in _spellings(root)):
        raise NoCopy("the worker command names the project folder itself")
    if re.search(r"(^|[\s\"'=/])\.\.(/|[\s\"']|$)", text):
        raise NoCopy("the worker command uses a path outside the project (..)")
    if any(os.environ.get(v) for v in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")):
        raise NoCopy("GIT_DIR, GIT_WORK_TREE or GIT_INDEX_FILE points Git at the shared repository")
    if not _repository(root) and any(_repository(p) for p in root.resolve().parents):
        raise NoCopy("the project is a folder inside a larger Git repository")
    for d in _tops(declared):
        if d.split("/")[0].lower() in (".taskrail", ".git") or not _straight(root, d):
            raise NoCopy(f"the declared output {d} is a link, lies outside the project or is TaskRail or Git data")
    found = _scan(root, _limit("TASKRAIL_COPY_MAX_FILES", MAX_FILES), _limit("TASKRAIL_COPY_MAX_MB", MAX_MB) << 20)
    _one_name_each(root, declared, found)
    base = os.path.normcase(os.path.realpath(root)).rstrip("\\/") + os.sep
    for name, (kind, target, *_) in found.items():
        if name.rsplit("/", 1)[-1].lower() == ".git" and kind != "dir":
            raise NoCopy(f"{name} points to Git data that would still be shared (a Git worktree or submodule)")
        if kind != "link":
            continue
        if any(name.startswith(d + "/") for d in _tops(declared)):
            raise NoCopy(f"the declared outputs contain a link ({name})")
        if os.path.isabs(target) or not (os.path.normcase(os.path.realpath(root / name)).rstrip("\\/") + os.sep).startswith(base):
            raise NoCopy(f"{name} is a link that leads out of the project or back to it by its full path, so a write through it would not stay in the copy")
        if os.path.normpath(os.path.join(os.path.dirname(name), target.replace("\\", "/"))).replace("\\", "/").split("/")[0] == "..":
            raise NoCopy(f"{name} is a link that leads out of the project")
    with contextlib.suppress(OSError):
        if re.search(r"(?mi)^\s*worktree\s*=", (root / ".git" / "config").read_text(encoding="utf-8", errors="replace")):
            raise NoCopy("the Git configuration names a work tree of its own")
    return found


def make(root: Path, place: Path, found: dict[str, tuple], bundle: Path) -> dict[str, tuple]:
    """Fill `place`/project. Returns its state, to tell later what the worker changed."""
    copy = place / "project"
    try:
        copy.mkdir(parents=True)
        for name, (kind, target, *_) in sorted(found.items()):
            src, dst = root / name, copy / name
            try:
                if kind == "dir":
                    dst.mkdir()
                elif kind == "link":
                    os.symlink(target, dst, target_is_directory=src.is_dir())
                else:
                    shutil.copy2(src, dst, follow_symlinks=False)
            except FileNotFoundError:
                if src.exists():
                    raise
        if bundle.is_dir():  # the task's own instructions for a model worker: input, not state
            shutil.copytree(bundle, copy / ".taskrail" / "bundle")
            forms = [(f(str(root)), f(str(copy))) for f in (str, lambda s: json.dumps(s)[1:-1])]
            for p in (copy / ".taskrail" / "bundle").rglob("*"):
                if p.suffix in (".md", ".json"):
                    text = p.read_text(encoding="utf-8")
                    for a, b in forms:
                        text = re.sub(re.escape(a) + r"(?![\w.-]|[\\/]+\.taskrail)", lambda m, b=b: b, text)
                    p.write_text(text, encoding="utf-8")
        return _scan(copy, strict=False)
    except OSError as exc:
        raise NoCopy(f"copying it failed ({type(exc).__name__}: {str(exc)[:200]})")


def rewritten(copy: Path, before: dict[str, tuple], declared: list[str]) -> bool:
    """The worker wrote to a declared output, be it the same contents again."""
    now, tops = _scan(copy, strict=False), _tops(declared)
    return any(before.get(n) != now.get(n) for n in before.keys() | now.keys() if any(n == t or n.startswith(t + "/") for t in tops))


def discarded(copy: Path, before: dict[str, tuple], declared: list[str]) -> list[str]:
    """Paths the worker changed besides the declared ones (by size and time). Caches are not listed; Git data is one entry."""
    now, tops, out = _scan(copy, strict=False), _tops(declared), set()
    for name in before.keys() | now.keys():
        parts = name.split("/")
        if before.get(name) == now.get(name) or any(name == t or name.startswith(t + "/") or t.startswith(name + "/") for t in tops) or _NOISE & set(parts):
            continue
        out.add("/".join(parts[:parts.index(".git") + 1]) + " (commits, index or settings)" if ".git" in parts else name)
    return sorted(out)


# ---------------------------------------------------------------- delivery
def _move(src: Path, dst: Path) -> None:
    """Move without replacing anything. Windows: another program (a virus scanner) may hold the file for a moment."""
    end = time.monotonic() + 3
    while True:
        try:
            if os.name != "nt" and src.is_file():
                os.link(src, dst)  # fails when something is there; rename would replace it
                src.unlink()
            else:
                if os.path.lexists(dst):
                    raise FileExistsError(f"{dst.name} exists")
                os.rename(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or time.monotonic() > end:
                raise
            time.sleep(0.05)


def digests(top: Path, declared: list[str]) -> dict[str, str | None]:
    return verify.deliverable_digests(top, _tops(declared))


def deliver(root: Path, place: Path, base: dict[str, str | None], record) -> tuple[bool, str]:
    """Bring the declared files (the keys of `base`) into the project. Returns (delivered, why not). `record(plan)` must store the plan on disk;
    plan["left"] names what could not be put back when it failed, and then the copy must be kept (`undo` can be repeated)."""
    copy = place / "project"
    changed = [d for d, h in digests(root, list(base)).items() if h != base[d] or not _straight(root, d) or h is None and os.path.lexists(root / d)]
    if changed:
        return False, f"{', '.join(changed[:5])} changed in the project while this task was working on a copy of it"
    new = digests(copy, list(base))
    odd = [d for d in new if new[d] is None or not _straight(copy, d)
           or (copy / d).is_dir() and any(k == "link" for k, *_ in _scan(copy / d, strict=False).values())]
    if odd:
        return False, f"{', '.join(odd[:5])} is missing, is or contains a link, or cannot be read"
    todo = [d for d in new if new[d] != base[d]]
    plan: dict[str, Any] = {"items": todo, "had": [base[d] is not None for d in todo], "new": [new[d] for d in todo]}
    record(plan)
    (place / "old").mkdir(exist_ok=True)
    try:
        for i, d in enumerate(todo):
            target = root / d
            if plan["had"][i]:
                _still_straight(root, d)
                _move(target, place / "old" / str(i))
                if verify.deliverable_digests(place / "old", [str(i)])[str(i)] != base[d]:
                    raise FileExistsError(f"{d} changed at the last moment")
            _still_straight(root, d)
            target.parent.mkdir(parents=True, exist_ok=True)
            _still_straight(root, d)
            _move(copy / d, target)
    except OSError as exc:
        plan["left"] = undo(root, place, plan)
        record(plan)
        return False, (f"the files could not be put in place ({type(exc).__name__}: {str(exc)[:200]})" + (f"; {kept(place, plan)}" if plan["left"] else ""))
    return True, ""


def kept(place: Path, plan: dict[str, Any]) -> str:
    names = [f"{d} (earlier contents: {place / 'old' / str(i)})" if os.path.lexists(place / "old" / str(i)) else d
             for i, d in enumerate(plan["items"]) if d in plan["left"]]
    return (f"an earlier delivery could not be taken back completely for {', '.join(names[:5])}. TaskRail tries again with every run or proof; "
            "make the path a normal, writable one, or move the earlier contents where you want them")


def _still_straight(root: Path, d: str) -> None:
    """Directly before each move. Another program of the same user could still win the moment in between on purpose (docs/TRUST_BOUNDARY.md)."""
    if not _straight(root, d):
        raise FileExistsError(f"{d} or a folder above it was replaced by a link")


def _same(a: Path, b: Path) -> bool:
    try:
        return a.is_file() and os.path.samefile(a, b)
    except OSError:
        return False


def undo(root: Path, place: Path, plan: dict[str, Any]) -> list[str]:
    """Take back a delivery that did not finish, each item for itself. Returns those that are not done; it can be repeated, also after a kill
    in the middle: one file under two names is a move that was cut off. What somebody else wrote there meanwhile stays."""
    left = []
    for i, d in reversed(list(enumerate(plan["items"]))):
        target, old, mine = root / d, place / "old" / str(i), place / "project" / d
        try:
            _still_straight(root, d)
            if _same(mine, target):
                target.unlink()
            if _same(old, target):
                old.unlink()
            if not os.path.lexists(mine) and os.path.lexists(target) and verify.deliverable_digests(root, [d])[d] == plan["new"][i]:
                mine.parent.mkdir(parents=True, exist_ok=True)
                _still_straight(root, d)
                _move(target, mine)
            if os.path.lexists(old):
                if os.path.lexists(target):
                    raise FileExistsError(d)
                _still_straight(root, d)
                _move(old, target)
        except OSError:
            left.append(d)
    return left[::-1]


def remove(place: Path) -> bool:
    """Delete one copy completely; False when something still holds it."""
    def writable(fn, path, _):  # Git keeps its objects read-only, which Windows does not delete
        with contextlib.suppress(OSError):
            os.chmod(os.path.dirname(path), 0o700)
            os.chmod(path, 0o700)
            fn(path)
    for wait in (0, 0.2, 1, 2):
        time.sleep(wait)
        if os.path.lexists(place):
            shutil.rmtree(place, **({"onexc": writable} if sys.version_info >= (3, 12) else {"onerror": writable}))
        if not os.path.lexists(place):
            with contextlib.suppress(OSError):
                place.parent.rmdir()
            return True
    return False
