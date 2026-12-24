"""The one redaction used by everything TaskRail writes for sharing (bundles, dispatch exports, issue comments, audits,
savings reports, benchmark submissions). The private record under `.taskrail/` and every gate keep reading raw data.

`redact(obj)` works on JSON-like data (keys and values); `redact_text(s)` on text, where a document, line or string that
is itself JSON is parsed and redacted as data, so escaped backslashes hide nothing and the result is still JSON.
Patterns recognise shapes, not meaning: see NOTICE for what they cannot catch.
"""
from __future__ import annotations

import functools, hashlib, io, itertools, json, os, pathlib, re, socket, tarfile, time

NOTICE = ("Redacted copy: credentials of known shapes, home directories, this machine's user and host name, e-mail and IP addresses were "
          "replaced by ~, <work>, <user>, <host>, <email>, <ip>, <key> or <secret>. Not caught: secrets of an unknown shape or without a telling "
          "name, encoded or split values, other people's and project names in prose, prompts and code. Read it before sharing. "
          "Digests recorded inside refer to the private originals, so this copy cannot be verified or used at a gate.")
RAW_WARNING = "WARNING: --raw: this export is NOT redacted. It can contain credentials, home paths, user names and captured output. Do not share it."

# A token starts after a non-word character, but also after an escaped newline or tab, a colour code (ESC[31m) or a %XX escape in the text.
_START = r"(?:(?<![A-Za-z0-9])|(?<=\\[nrtbf])|(?<=\dm)|(?<=%[0-9A-Fa-f]{2}))"
_SEP = r"(?:[\\/]+|%5[Cc]|%2[Ff])"
_WORDS = r"[^\\/\s\"'`:;,<>|*?%$()\[\]{}]+"

_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----(?:[^-\"{}]|-(?!----))*(?:-----END [A-Z0-9 ]*-----)?")
_PEM_BEGIN, _PEM_END = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY"), re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY")

_KEYS = [re.compile(_START + p) for p in (
    r"[sr]k[-_][A-Za-z0-9_-]{16,}",                              # OpenAI, Anthropic, OpenRouter, Stripe
    r"(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{20,}", r"glpat-[A-Za-z0-9_-]{16,}",
    r"(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Za-z])", r"AIza[0-9A-Za-z_-]{30,}", r"ya29\.[0-9A-Za-z_-]{20,}",
    r"xox[a-z]-[A-Za-z0-9-]{10,}", r"(?:hf|gsk|npm)_[A-Za-z0-9]{20,}", r"pypi-[A-Za-z0-9_-]{20,}",
    r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*",  # JWT
)]
_BEARER = re.compile(r"(?i)\b(bearer|basic)([ \t]+)(?=[A-Za-z0-9+/._~-]*[0-9A-Z+/=])[A-Za-z0-9+/._~=-]{12,}")
_URLUSER = re.compile(r"(?<=://)[^/\s:@\"']+:[^/\s@\"']+(?=@)")

_NAME = (r"(?:api[_-]?key|(?:seal|sign(?:ing)?|encrypt(?:ion)?|master)[_-]?key|access[_-]?key(?:[_-]?id)?|account[_-]?key|private[_-]?key|secret[_-]?key|secret|token|password|passwd|passphrase|credentials?)")
_SECRET_KEY = re.compile(r"(?i)(?:" + _NAME + r"|authorization|cookie)$")
_SECRET_FLAG = re.compile(r"(?i)^--?[\w-]*" + _NAME + r"$")
_VALUE = (r"(?P<val>\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|\\+[\"'].*?\\+[\"']|(?:[^\s\"'\\]|\\(?![nrt\"'\\]))+)")
_ASSIGN = re.compile(r"(?i)(?P<name>" + _NAME + r")(?P<sep>\\*[\"']?\]?(?:[ \t]*:[ \t]*[A-Za-z_][\w.\[\], |]{0,60}?(?=[ \t]*=(?!=)))?[ \t]*(?::=|=(?!=)|:(?!:))[ \t]*)" + _VALUE)
_FLAG_ARG = re.compile(r"(?i)(?<![\w-])(--?[\w-]*" + _NAME + r"[ \t]+)(?!-)" + _VALUE)  # `--password value`
_HEADER = re.compile(r"(?i)((?:set-|proxy-)?(?:authorization|cookie)(\\*[\"'])?[ \t]*:[ \t]*(\\*[\"'])?)((?:(?!\\[nr])[^\r\n])+)")
_CODE = re.compile(r"[A-Za-z_]\w*(?:\.\w+)*[(\[](?:.*[)\],][.:;,)\]]*)?\Z")  # `get_token()`, `request.form[`: an expression, not a value
_NOT_A_SECRET = re.compile(r"(?:|(?i:none|null|true|false|undefined|unknown|ok|pass(?:ed)?|fail(?:ed)?|error|skipped|missing|required|invalid|expected|reported)[.,;)}\]]*"
                           r"|<[\w-]+>|\*+|\.\.\.|\$\{?[A-Z_][A-Z0-9_]*\}?|%[A-Z_][A-Z0-9_]*%)\Z", re.S)

_EMAIL = re.compile(r"(?P<esc>\\[nrtbf])?(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+(?:@|%40)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?!(?:png|jpe?g|svg|gif|webp)\b)[A-Za-z]{2,}")
_EMAIL_ESC = re.compile(r"(?<=\\[nrtbf])[A-Za-z0-9._%+-]+(?:@|%40)[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_IP = re.compile(r"\b(?!127\.|0\.0\.0\.0\b)(?:\d{1,3}\.){3}\d{1,3}\b")
_SIGNED = re.compile(r"(?m)((?:Author|Commit|Committer|Co-Authored-By|Signed-off-by|Reviewed-by): )[^<\n]+(?= <)")
_FINETUNE = re.compile(r"\b(ft:[^:\s\"']+:)[^:\s\"',}]+")

_WIN_HOME = re.compile(r"(?i)(?:" + _START + r"[a-z](?::|%3A)" + _SEP + r"|(?:/mnt|/cygdrive)?/[a-z]/)(?:users|documents and settings)" + _SEP
                       + r"(?!(?:public|shared|default)\b)" + _WORDS + r"(?:(?: [\w.'-]+){1,3}(?=[\\/])|(?-i:(?: [A-Z][\w.'-]*){1,2})(?=[\"'\r\n]|\\+[\"'nr]|\Z))?")
_WSL_HOME = re.compile(r"(?i)(?<!\\)\\+wsl(?:\$|\.localhost)\\+[^\\\s]+\\+home\\+" + _WORDS)
_NIX_HOME = re.compile(r"(?:(?<!\\)\\*/+|%2[Ff])(?:home|Users)(?:\\*/+|%2[Ff])(?!(?:Shared|Public)\b)" + _WORDS)
_SLUG_HOME = re.compile(r"(?i)(?:\b[A-Z]--Users-|(?<![\w-])-(?:home|Users)-)[^-\s\\/\"']+")  # agent runtimes name folders after a path this way

_PERSON_KEYS = {"username", "user_name", "hostname", "host_name", "computername", "approved_by", "rejected_by", "by"}
_ROLES = {"reviewer", "human", "operator", "owner", "verifier", "agent", "user", "worker", "independent-reviewer", "localhost"}
# account and machine names that are ordinary words here: replacing them everywhere would damage the text (as part of a home path they still go)
_COMMON = _ROLES | {"root", "admin", "administrator", "users", "runner", "test", "tests", "ubuntu", "debian", "docker", "node", "app", "home", "build",
                    "default", "guest", "system", "task", "tasks", "taskrail", "claude", "codex", "openclaw", "python", "model", "local", "main", "work", "status",
                    "max", "min", "dev", "api", "git", "new", "run", "bot"}


def _relative(m):
    """True when `/home/x` or `/Users/x` is a folder inside a relative path or a web address (`src/home/index.tsx`), not a home directory."""
    before = m.string[max(0, m.start() - 256):m.start()]
    tok = re.search(r"[\w.~+/-]*\Z", before).group()
    if not tok or tok.startswith(("-", "~")) or re.match(r"\d*m(?:/|\Z)", tok) or not tok.strip("./") and ".." in tok:
        return False
    head = before[:len(before) - len(tok)]
    if head.endswith("\\") and re.match(r"[nrtbf](?:/|\Z)", tok):
        return False
    if tok.startswith("//") and head.endswith(":"):
        return not head.endswith("file:")
    return not tok.startswith("/")


def _header(m):
    """An Authorization or Cookie header: the rest of the line, or up to the closing quote when the header or its value is quoted."""
    val, tail = m.group(4), ""
    opened = m.group(3) or re.search(r"(?:\\*[\"'])?\Z", m.string[max(0, m.start() - 16):m.start()]).group()
    if opened:  # only the same quote, escaped as often, closes it: a cookie can hold quoted values of its own
        cut = re.search(r"(?<!\\)" + re.escape(opened), val)
        if cut:
            val, tail = val[:cut.start()], val[cut.start():]
    if _NOT_A_SECRET.match(val.strip()):
        return m.group()
    return m.group(1) + "<secret>" + tail


def _assign(m):
    name, sep, val = m.group("name", "sep", "val")
    bare = val.strip("\\\"'")
    keep = name + sep + _ASSIGN.sub(_assign, val)  # the skipped value can hold another assignment
    if _NOT_A_SECRET.match(bare) or val == bare and _CODE.match(bare):
        return keep
    soft = re.search(r"(?i)token|credential", name)
    if soft and (bare.isdigit() or ":" in sep and val == bare and not re.search(r"\d", bare) and len(bare) < 16):
        return keep  # a count, or prose such as "unexpected token: foo"
    q = re.match(r"\\*[\"']", val)
    return name + sep + (q.group() + "<secret>" + q.group() if q else "<secret>")


# (label, pattern, replacement): order matters, credentials go before the patterns that could cut them in half
_RULES = [("private key", _PEM, "<key>"), ("home path", _WIN_HOME, "~"), ("home path", _WSL_HOME, "~"),
          ("home path", _NIX_HOME, lambda m: m.group() if _relative(m) else "~"), ("home path", _SLUG_HOME, "~"),
          *[("key", p, "<key>") for p in _KEYS], ("header", _HEADER, _header), ("key", _BEARER, r"\1\2<key>"), ("login in URL", _URLUSER, "<secret>"),
          ("named secret", _ASSIGN, _assign), ("named secret", _FLAG_ARG, r"\1<secret>"), ("name", _SIGNED, r"\1<user>"), ("email", _EMAIL_ESC, "<email>"), ("email", _EMAIL, lambda m: (m.group("esc") or "") + "<email>"),
          ("private model name", _FINETUNE, r"\1<org>"), ("ip", _IP, "<ip>")]


def _path_re(p):
    """A literal path in every spelling: either slash, any number of escaping backslashes, git-bash and WSL drive forms."""
    parts = [x for x in re.split(r"[\\/]+", str(p)) if x]
    if len(parts) < 2 and not (parts and str(p).startswith("/")):
        return None
    drive = re.fullmatch(r"([A-Za-z]):", parts[0])
    if drive:
        d = drive.group(1)
        head = rf"(?:{_START}{d}(?::|%3A){_SEP}|(?:/mnt|/cygdrive)?/{d}/)"
        parts = parts[1:]
    else:
        head = r"(?<![\\/])" + _SEP
    return re.compile(head + _SEP.join(map(re.escape, parts)) + r"(?![\w-])", re.I if drive else 0)


@functools.lru_cache(maxsize=64)
def _literals(root, home, users, hosts):
    out = []
    for p, rep in ([(root, "<work>"), (os.path.realpath(root), "<work>")] if root else []) + [(h, "~") for h in home]:
        rx = _path_re(p) if p else None
        if rx:
            out.append((rx, rep))
    for names, rep in ((hosts, "<host>"), (users, "<user>")):
        for n in sorted({n for n in names if n and len(n) >= 3 and n.lower() not in _COMMON}, key=len, reverse=True):
            out.append((re.compile(r"(?:(?<!\w)|(?<=\\[nrtbf])|(?<=\[\dm)|(?<=\d\dm))" + re.escape(n) + r"(?!\w)", re.I), rep))
    return out


def _local(root):
    env = os.environ.get
    home = tuple(dict.fromkeys(h for h in (os.path.expanduser("~"), env("USERPROFILE"), env("HOME")) if h))
    host = socket.gethostname()
    users = (env("USERNAME"), env("USER"), env("LOGNAME"), *(re.split(r"[\\/]+", h.rstrip("\\/"))[-1] for h in home))
    return _literals(str(root) if root else None, home, users, (host, host.split(".")[0], env("COMPUTERNAME"), env("HOSTNAME")))


def _plain(s, lits):
    for rx, rep in lits:
        s = rx.sub(rep, s)
    for _, rx, rep in _RULES:
        s = rx.sub(rep, s)
    return s


def _pairs(pairs, repeated):
    """A JSON object in which a repeated name is kept as `name#2`: a plain dict would drop the first value without a look at it."""
    out = {}
    for k, v in pairs:
        base, n = k, 2
        while k in out:
            k, n = f"{base}#{n}", n + 1
            repeated.append(k)
        out[k] = v
    return out


def _text(s, lits, depth=0):
    if len(s) < 3:
        return s
    if depth < 8 and s.lstrip()[:1] in ("{", "[", '"'):
        try:
            repeated = []
            obj = json.loads(s, object_pairs_hook=lambda p: _pairs(p, repeated))
        except (ValueError, RecursionError):
            pass
        else:
            new = _walk(obj, lits, depth + 1)
            if new == obj and not repeated:
                return s
            indent = 2 if "\n" in s.strip() else None
            body = json.dumps(new, ensure_ascii=False, indent=indent)
            if re.search("[\ud800-\udfff]", body):  # half a character pair is valid only as an escape
                body = json.dumps(new, indent=indent)
            return body + s[len(s.rstrip()):]
    s = _PEM.sub("<key>", s)
    lines = s.splitlines(keepends=True)
    if len(lines) < 2:
        return _plain(s, lits)
    out = []  # one JSON record per line, or JSON between other output: such lines are read as data, the rest in one go
    for is_json, group in itertools.groupby(lines, lambda x: x.lstrip()[:1] in ("{", "[", '"')):
        out += [_text(x, lits, depth) for x in group] if is_json else [_plain("".join(group), lits)]
    return "".join(out)


def _walk(o, lits, depth=0, force=False):
    if isinstance(o, str):
        return "<secret>" if force and not _NOT_A_SECRET.match(o) else _text(o, lits, depth)
    if isinstance(o, (list, tuple)):
        out, in_pem, prev = [], False, None
        for x in o:
            if isinstance(x, str):
                begins = _PEM_BEGIN.search(x) and not _PEM_END.search(x)
                if in_pem or begins:  # a key stored as a list of lines
                    in_pem = not _PEM_END.search(x)
                    out.append("<key>")
                    prev = x
                    continue
            out.append(_walk(x, lits, depth, force or bool(isinstance(prev, str) and _SECRET_FLAG.match(prev))))
            prev = x
        return out
    if isinstance(o, dict):
        out, paths = {}, [x for x in lits if x[1] in ("<work>", "~")]  # a user name can be part of a field name: not replaced in keys
        for k, v in o.items():
            nk = _text(k, paths, depth) if isinstance(k, str) else k
            base, n = nk, 2
            while nk in out:
                nk, n = f"{base}#{n}", n + 1
            name = re.sub(r"(?:#\d+)+\Z", "", k) if isinstance(k, str) else ""
            if name.lower() in _PERSON_KEYS and isinstance(v, str) and v and v.lower() not in _ROLES:
                out[nk] = "<host>" if "host" in name.lower() or "computer" in name.lower() else "<user>"
            elif _SECRET_KEY.search(name) and isinstance(v, dict):
                out[nk] = _walk(v, lits, depth, "all" if re.search(r"(?i)(?:password|passwd|passphrase|secret|cookie|authorization)$", name) else True)
            elif _SECRET_KEY.search(name):
                numeric = isinstance(v, (int, float)) and not isinstance(v, bool) and name.lower() in ("password", "passwd", "passphrase", "secret")
                out[nk] = "<secret>" if numeric else _walk(v, lits, depth, True)
            else:
                out[nk] = _walk(v, lits, depth, force if force == "all" else bool(force) and name.lower() in ("value", "data", "key"))
        return out
    return o


def redact(obj, root=None, identity=True):
    """A redacted copy of JSON-like data; keys and values. `root`: the workspace, shown as <work>. identity=False skips what is only
    known about this machine (its user, host and home), for results that must be the same everywhere."""
    return _walk(obj, _local(root) if identity else [])


def redact_text(s, root=None, identity=True):
    return _text(s, _local(root) if identity else [])


def find_private(s):
    """Label of the first private-looking shape in a string, or None (same patterns, nothing about this machine)."""
    for label, rx, rep in _RULES:
        if rx.sub(rep, s) != s:
            return label
    return None


def redact_bytes(data, root=None):
    """Redacted UTF-8 bytes, or None for binary content, which cannot be checked."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return redact_text(data.decode("utf-16"), root).encode("utf-8")
        except UnicodeDecodeError:
            return None
    if b"\0" in data:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    new = redact_text(text, root)
    return data if new == text else new.encode("utf-8")


def files_under(path, arc):
    """(file, archive name) pairs below a file or directory."""
    path = pathlib.Path(path)
    if path.is_dir() and not path.is_symlink():
        return [(p, f"{arc}/{p.relative_to(path).as_posix()}") for p in sorted(path.rglob("*")) if p.is_symlink() or p.is_file()]
    return [(path, arc)]


def write_bundle(out, files, root, notice_name, extra=None, raw=False):
    """Write a .tar.gz from (file, archive name) pairs and a JSON notice; the files on disk are not touched. Returns the notice."""
    from .router import DENY_PATH  # the file tool's list of secret file names
    notice_name = notice_name if raw else redact_text(notice_name, root)
    included, omitted, seen, top = [], [], {notice_name}, pathlib.Path(root)
    state, real_state = top / ".taskrail", pathlib.Path(os.path.realpath(top / ".taskrail"))

    def linked(path):
        """The file is a link, or is reached through a linked folder."""
        for base, real in ((state, real_state), (top, pathlib.Path(os.path.realpath(top)))):
            if path.is_relative_to(base):
                return os.path.normcase(os.path.realpath(path)) != os.path.normcase(real / path.relative_to(base))
        return path.is_symlink()
    with tarfile.open(out, "w:gz") as tar:
        def put(name, data, mtime):
            info = tarfile.TarInfo(name)  # no owner, group or mode: they would name the account
            info.size, info.mtime = len(data), int(mtime)
            tar.addfile(info, io.BytesIO(data))
        for path, arc in files:
            if raw:
                tar.add(path, arcname=arc)
                included.append(arc)
                continue
            name = base = redact_text(arc, root)
            n = 2
            while name in seen:
                name, n = f"{base}#{n}", n + 1
            seen.add(name)
            if linked(path):
                omitted.append({"file": name, "reason": "link"})
                continue
            if DENY_PATH.search(arc):
                omitted.append({"file": name, "reason": "secret file name"})
                continue
            data = path.read_bytes()
            new = redact_bytes(data, root)
            if new is None:
                omitted.append({"file": name, "reason": "binary, cannot be checked", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
                continue
            put(name, new, path.stat().st_mtime)
            included.append(name)
        notice = {**(extra or {}), "included_files": included, "included_count": len(included), "omitted_files": omitted, "redacted": not raw,
                  "notice": RAW_WARNING if raw else NOTICE}
        if not raw:
            notice = redact(notice, root)
        put(notice_name, json.dumps(notice, indent=2, sort_keys=True).encode("utf-8"), time.time())
    return notice
