"""Protected context, deterministic pruning, working state and a recoverable archive. Standard library only, no model calls.

Design rule (from experiments 3 and 4): do not try to PREDICT which history is important with a cheap detector; instead decide what is SAFE TO REMOVE
and keep everything else addressable.

1. Protected context   - the task spec and acceptance criteria are never pruned; every sentence in the project history that contains normative language
                         (must / never / always / required / shall / exactly / only / ...) goes into an obligation ledger with a source reference. The
                         filter is deliberately high-recall and low-precision: a sentence WITHOUT such language is archived (still retrievable), one WITH it is kept.
                         Records that state they are superseded, rejected or withdrawn are NOT put in the ledger; they leave a pointer instead.
2. Deterministic pruning - repeated reads of an unchanged file, reads made obsolete by a later write, and exact duplicate tool outputs are archived with a pointer.
3. Working state       - an append-only file where the agent records commitments and artifacts during its NORMAL calls (no extra model call).
4. Recoverable memory  - everything pruned stays in the archive (the original records), found again with the existing BM25 retrieval or by reference.

Model-written summaries are never authoritative: the ledger quotes the original sentence and its source.
"""
from __future__ import annotations

import hashlib, json, pathlib, re, time

from . import context

NORMATIVE = re.compile(
    r"\b(must(?:\s+not)?|never|always|shall(?:\s+not)?|required?|requires|do\s+not|don't|forbidden|prohibited|mandatory|may\s+not|cannot|exactly|only|"
    r"at\s+least|at\s+most|no\s+more\s+than|is\s+capped|are\s+capped|in\s+the\s+form|stored\s+as|rounded|rounds|half[- ]even)\b", re.I)
INACTIVE = re.compile(r"\bStatus:?\*{0,2}\s*:?\s*(Superseded|Rejected|Deprecated|Withdrawn|Obsolete)\b", re.I)
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")


def sha(s):
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:16]


def is_inactive(text):
    """A record that explicitly says it is superseded / rejected / deprecated / withdrawn (header area only)."""
    return bool(INACTIVE.search("\n".join(text.splitlines()[:14])))


def normative_sentences(text):
    out = []
    for s in SENT_SPLIT.split(text):
        s = s.strip()
        if s.startswith(("---", "```")):
            continue
        # headings, table rows and list items can carry requirements ("| Rounding | must be half-even |"): keep them, minus the markup
        s = re.sub(r"^(#+\s*|[-*+]\s+|\|\s*)", "", s).replace("|", " ; ").strip()
        if len(s) < 8:
            continue
        if NORMATIVE.search(s):
            out.append(s)
    return out


def obligation_ledger(store):
    """Every normative sentence of every ACTIVE record, deduplicated, with its source reference. Inactive records leave one pointer line."""
    entries, pointers, seen = [], [], set()
    for doc, chunks in sorted(store.by_doc.items()):
        full = "\n".join(c.text for c in chunks)
        if is_inactive(full):
            pointers.append({"ref": doc, "note": "marked superseded/rejected/deprecated; excluded from the ledger, still retrievable"})
            continue
        for s in normative_sentences(full):
            key = re.sub(r"\W+", " ", s.lower()).strip()
            if key in seen:
                continue
            seen.add(key)
            entries.append({"ref": doc, "text": s[:320]})
    return entries, pointers


def render_ledger(entries, pointers=()):
    lines = [f"- ({e['ref']}) {e['text']}" for e in entries]
    lines += [f"- ({p['ref']}) [{p['note']}]" for p in pointers]
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------------------------ transcript pruning
def prune_transcript(events):
    """events: list of dicts {turn, kind: 'read'|'write'|'tool'|'instruction', path?, text, protected?}. Returns (kept, archived).
    Archived events are replaced in context by a one-line pointer; the originals stay in the archive. Deterministic; never prunes protected events.
    Identity is by CONTENT, not path: an earlier read is archived only when a later read returned identical content, or when the file was
    written afterwards. A re-read with DIFFERENT content and no recorded write is kept (the change is unexplained and may matter)."""
    last_write = {}
    later_same = set()      # indexes of reads whose exact content is read again later
    seen_later = {}
    for i in range(len(events) - 1, -1, -1):
        e = events[i]
        if e["kind"] == "read":
            k = (e["path"], sha(e["text"]))
            if k in seen_later:
                later_same.add(i)
            seen_later.setdefault(k, i)
    for i, e in enumerate(events):
        if e["kind"] == "write":
            last_write[e["path"]] = i
    kept, archived, seen_out = [], [], {}
    for i, e in enumerate(events):
        why = None
        if not e.get("protected") and e["kind"] != "instruction":
            if e["kind"] == "read":
                if i in later_same:
                    why = "repeated read: a later read of the same path returned identical content"
                elif e["path"] in last_write and last_write[e["path"]] > i:
                    why = "obsolete read: the file was written afterwards"
            if why is None and e["kind"] == "tool":
                h = sha(e["text"])
                if h in seen_out:
                    why = f"duplicate tool output of turn {seen_out[h]}"
                seen_out.setdefault(h, e["turn"])
        if why:
            archived.append({**e, "why": why, "pointer": f"[archived turn {e['turn']} {e['kind']} {e.get('path', '')} sha={sha(e['text'])}: {why}]"})
        else:
            kept.append(e)
    return kept, archived


def contract_obligations(contract):
    """Authoritative obligations from the FROZEN acceptance contract (structured task state, not keyword extraction). They carry the
    contract's hash and version as provenance and are never pruned or summarised; keyword-found ledger entries are supplementary."""
    ref = f"contract v{contract.get('version')} {str(contract.get('contract_sha', ''))[:12]}"
    out = [{"ref": ref, "authoritative": True, "text": "Objective: " + str(contract.get("objective"))}]
    out += [{"ref": ref, "authoritative": True, "text": f"Acceptance ({'mandatory' if c.get('mandatory', True) else 'optional'}): {c.get('name')}"} for c in contract.get("acceptance", [])]
    out += [{"ref": ref, "authoritative": True, "text": "Constraint: " + str(c)} for c in contract.get("constraints", [])]
    out += [{"ref": ref, "authoritative": True, "text": "Deliverable: " + str(d)} for d in contract.get("deliverables", [])]
    v = contract.get("verification") or {}
    out.append({"ref": ref, "authoritative": True, "text": f"Verification level {v.get('level', 'L1')}" + ("; consequential: needs human approval" if v.get("consequential") else "")})
    return out


class Archive:
    """Pruned originals, indexed for cheap retrieval (the existing BM25 store) and addressable by reference."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def add(self, archived):
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            for a in archived:
                f.write(json.dumps({k: a[k] for k in ("turn", "kind", "path", "text", "why", "pointer") if k in a}, sort_keys=True) + "\n")

    def records(self):
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def search(self, query, k=3):
        recs = self.records()
        # lightweight, dependency-free ranking: term overlap (archives are small; the history store uses BM25)
        q = set(context.tokens(query))
        scored = sorted(((len(q & set(context.tokens(r["text"] + " " + (r.get("path") or "")))), i) for i, r in enumerate(recs)), reverse=True)
        return [recs[i] for s, i in scored[:k] if s > 0]


class WorkingState:
    """Append-only commitments and artifacts recorded by the agent during its normal calls (no separate model call, never summarised by a model)."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def add(self, kind, text, ref=""):
        assert kind in ("commitment", "artifact", "decision", "question", "done")
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "kind": kind, "text": text, "ref": ref}, sort_keys=True) + "\n")

    def entries(self):
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def open_items(self):
        """Commitments and questions not closed by a later 'done' entry that quotes their text."""
        es = self.entries()
        done = {e["text"] for e in es if e["kind"] == "done"}
        return [e for e in es if e["kind"] in ("commitment", "question") and e["text"] not in done]
