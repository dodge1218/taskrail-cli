"""Content-addressed, dependency-aware context store for bounded-context execution (stdlib only, deterministic, no model calls).

Total project knowledge lives OUTSIDE the prompt as chunks addressed by hash. Each inference call gets a bounded view assembled by code:
BM25 retrieval over the chunks, one hop of dependency expansion (a retrieved record that mentions or is mentioned by another one brings
that one along, so supersession chains surface), a token budget, and references (not text) for what did not fit. Nothing here calls a model.
"""
from __future__ import annotations

import hashlib, math, pathlib, re

ID_RE = re.compile(r"\b(?:ADR|INC|TKT|SES|NOTE)-[A-Za-z0-9-]*\d\b")
WORD = re.compile(r"[a-z0-9_]+")
STOP = set("the a an and or of to in on for is are was were be by with as at it this that from not no we our i you if then than so".split())


TITLE_W = 1  # BM25F-style weight of a record's path and heading words relative to its body words


def est_tokens(s):
    return (len(s) + 3) // 4


def tokens(s):
    return [w for w in WORD.findall(s.lower()) if w not in STOP and len(w) > 1]


class Chunk:
    __slots__ = ("id", "path", "doc", "heading", "text", "mentions", "tf", "n")

    def __init__(self, path, doc, heading, text):
        self.id = "c:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]  # content address
        self.path, self.doc, self.heading, self.text = path, doc, heading, text
        self.mentions = {m for m in ID_RE.findall(text) if m != doc}
        self.tf, toks = {}, tokens(path + " " + heading) * TITLE_W + tokens(text)
        for t in toks:
            self.tf[t] = self.tf.get(t, 0) + 1
        self.n = len(toks)


def _doc_id(path):
    m = ID_RE.search(path.replace("\\", "/").rsplit("/", 1)[-1])
    return m.group(0) if m else path


def chunk_file(rel, text, max_chars=2400):
    """Whole document if small; else split at markdown headings and merge tiny sections."""
    doc = _doc_id(rel)
    if len(text) <= max_chars:
        return [Chunk(rel, doc, (text.splitlines() or [""])[0].lstrip("# ").strip(), text)]
    parts, cur, head = [], [], rel
    for ln in text.splitlines():
        if ln.startswith("#") and cur and sum(map(len, cur)) > 400:
            parts.append((head, "\n".join(cur)))
            cur = []
        if ln.startswith("#"):
            head = ln.lstrip("# ").strip()
        cur.append(ln)
    if cur:
        parts.append((head, "\n".join(cur)))
    return [Chunk(rel, doc, h, t) for h, t in parts]


class Store:
    def __init__(self, chunks):
        self.chunks = {c.id: c for c in chunks}
        self.by_doc = {}
        for c in chunks:
            self.by_doc.setdefault(c.doc, []).append(c)
        self.reverse = {}  # doc id -> chunks that mention it
        for c in chunks:
            for m in c.mentions:
                self.reverse.setdefault(m, []).append(c)
        self.df = {}
        for c in chunks:
            for t in c.tf:
                self.df[t] = self.df.get(t, 0) + 1
        self.avg = (sum(c.n for c in chunks) / len(chunks)) if chunks else 1.0

    @classmethod
    def from_dir(cls, root, rel="docs/history"):
        root = pathlib.Path(root)
        chunks = []
        for p in sorted((root / rel).rglob("*.md")) if (root / rel).exists() else []:
            chunks += chunk_file(p.relative_to(root).as_posix(), p.read_text(encoding="utf-8", errors="replace"))
        return cls(chunks)

    def total_tokens(self):
        return sum(est_tokens(c.text) for c in self.chunks.values())

    def score(self, q_tokens, c, k1=1.5, b=0.75):
        N, s = len(self.chunks), 0.0
        for t in set(q_tokens):
            f = c.tf.get(t, 0)
            if f:
                idf = math.log(1 + (N - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * c.n / self.avg))
        return s

    def search(self, query, k=8, exclude=()):
        q = tokens(query) + [m.lower().replace("-", "_") for m in ID_RE.findall(query)] * 3
        ids = {m for m in ID_RE.findall(query)}
        scored = []
        for c in self.chunks.values():
            if c.id in exclude:
                continue
            s = self.score(q, c) + (50.0 if c.doc in ids else 0.0)  # an explicitly named record always wins
            if s > 0:
                scored.append((s, c.id, c))
        scored.sort(key=lambda x: (-x[0], x[1]))  # deterministic tie-break on content address
        return [c for _, _, c in scored[:k]]

    def expand(self, hits, limit=4):
        """One hop: records the hits mention, and records that mention the hits (e.g. 'supersedes ADR-009')."""
        have = {c.id for c in hits}
        extra = []
        for c in hits:
            for m in sorted(c.mentions):
                extra += self.by_doc.get(m, [])[:1]
            extra += sorted(self.reverse.get(c.doc, []), key=lambda x: x.id)[:2]
        out = []
        for c in extra:
            if c.id not in have:
                have.add(c.id)
                out.append(c)
        return out[:limit]

    def get(self, ref):
        ref = ref.strip()
        if ref in self.chunks:
            return self.chunks[ref]
        if "c:" + ref in self.chunks:
            return self.chunks["c:" + ref]
        d = self.by_doc.get(ref)
        return d[0] if d else None

    def index_lines(self, limit=400):
        return [f"{c.id} {c.path} :: {c.heading[:70]}" for c in sorted(self.chunks.values(), key=lambda x: x.path)][:limit]


def assemble(store, query, budget_tokens, seen=(), expand=True, k=10):
    """Deterministic bounded view. Returns (text, shown_chunk_ids, ref_chunk_ids)."""
    hits = store.search(query, k=k, exclude=seen)
    cand = hits + (store.expand(hits) if expand else [])
    shown, refs, used = [], [], 0
    for c in cand:
        t = est_tokens(c.text)
        if used + t <= budget_tokens:
            shown.append(c)
            used += t
        else:
            refs.append(c)
    body = "\n\n".join(f"[{c.id} {c.path}]\n{c.text.strip()}" for c in shown)
    if refs:
        body += "\n\nMORE (references only; fetch with recall(ref=...)):\n" + "\n".join(f"- {c.id} {c.path} :: {c.heading[:60]}" for c in refs)
    return body, [c.id for c in shown], [c.id for c in refs]


class State:
    """Incremental state: one small record per finished node, plus the deterministic list of files changed so far."""

    def __init__(self):
        self.items = []  # (step_no, text)
        self.files = {}

    def add(self, step_no, text):
        self.items.append((step_no, text.strip()[:700]))

    def view(self, query, k=3, last=1):
        if not self.items:
            return "(none yet)"
        q = tokens(query)
        scored = sorted(self.items[:-last] if last else self.items,
                        key=lambda it: (-sum(1 for t in set(q) if t in tokens(it[1])), -it[0]))[:k]
        keep = {n for n, _ in scored} | {n for n, _ in self.items[-last:]} if last else {n for n, _ in scored}
        return "\n".join(f"step {n}: {t}" for n, t in self.items if n in keep)
