"""Deterministic tool-output compression with recoverable full output. Standard library only, no model call.

Idea credit: RTK (rtk-ai/rtk, Apache-2.0) filters command output before it reaches the model; no RTK code is used here.
TaskRail's version keeps every line that can carry acceptance evidence and stores the full output for retrieval:

  kept verbatim  error / failure / exception / warning / assertion lines, tracebacks (whole block), file:line locations,
                 exit codes, test-summary lines ("3 failed, 12 passed", "Ran 40 tests", "OK", "FAILED"), the first
                 HEAD lines and the last TAIL lines
  collapsed      runs of lines that differ only in numbers (progress, download and per-item logs) -> first line + "[xN similar]"
  removed        ANSI colour codes, carriage-return progress redraws, blank-line runs
  stored         the full original output, under <store>/<sha12>.log; the compressed text ends with a pointer to it

Kept lines are never rewritten, so numbers, identifiers and paths inside them are exact. Outputs at or under `limit`
characters are returned unchanged (only ANSI codes and \\r redraws removed).
"""
from __future__ import annotations

import hashlib, pathlib, re

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PROTECT = re.compile(
    r"error|fail|exception|traceback|warn|assert|panic|fatal|denied|refused|not found|no such|cannot|can't|unable|"
    r"invalid|missing|undefined|unresolved|timed? ?out|segfault|abort|exit (code|status)|returned non-zero|"
    r"\b\d+ (passed|failed|skipped|errors?|warnings?|deselected)\b|^ran \d+ tests?|^ok\b|^(fail|failed)\b|sorry|unsolved goals|type mismatch",
    re.I)
LOCATION = re.compile(r"(\b[\w./\\-]+\.\w{1,6}:\d+(:\d+)?\b)|(\bline \d+\b)|(^\s*File \".*\", line \d+)")
NUM = re.compile(r"\d+(\.\d+)?")
HEAD, TAIL = 15, 30


def _clean(text):
    text = ANSI.sub("", text)
    out = []
    for line in text.split("\n"):
        if "\r" in line:
            line = line.rsplit("\r", 1)[-1] if line.rstrip("\r") else line.rstrip("\r")
        out.append(line)
    return out


def _important(line):
    return bool(PROTECT.search(line) or LOCATION.search(line))


LINE_MAX = 400  # a single huge line (minified JSON, base64) must not use the whole budget


def _fit(out, budget):
    """Choose lines by priority, not by position: the last lines (where results and summaries are), then distinct
    evidence lines (errors, warnings, locations, test summaries; exact repeats counted once), then the opening lines.
    Original order is kept and every gap is marked."""
    clip = lambda x: x if len(x) <= LINE_MAX else x[:LINE_MAX] + f" [... {len(x) - LINE_MAX:,} chars cut]"
    chosen, used, seen = {}, 0, {}

    def take(i, cap):
        nonlocal used
        t = clip(out[i])
        if i in chosen or used + len(t) + 1 > cap:
            return False
        chosen[i] = t; used += len(t) + 1
        return True
    for i in range(len(out) - 1, -1, -1):  # 1. tail, up to 40% of the budget
        if not take(i, budget * 0.4):
            break
    for i, l in enumerate(out):  # 2. distinct evidence lines, up to 90%
        if _important(l):
            k = l.strip()  # exact repeats only: errors at different locations are different evidence
            if k in seen:
                seen[k][1] += 1
                continue
            if take(i, budget * 0.9):
                seen[k] = [i, 1]
    for i in range(len(out)):  # 3. head, to the budget
        if not take(i, budget):
            break
    for i, c in seen.values():
        if c > 1:
            chosen[i] += f"   [x{c} similar lines]"
    res, prev = [], -1
    for i in sorted(chosen):
        if i > prev + 1:
            res.append(f"[... {i - prev - 1} lines omitted; full output stored ...]")
        res.append(chosen[i]); prev = i
    if prev < len(out) - 1:
        res.append(f"[... {len(out) - 1 - prev} lines omitted; full output stored ...]")
    return "\n".join(res)


def compress(text, limit=4000, store=None, label="output", pointer_prefix=None):
    """-> (text_for_model, meta). meta: original_chars, kept_chars, lines, kept_lines, protected_lines, stored (path or None)."""
    lines = _clean(text or "")
    cleaned = "\n".join(lines)
    meta = {"original_chars": len(text or ""), "lines": len(lines), "stored": None}
    if len(cleaned) <= limit:
        meta.update(kept_chars=len(cleaned), kept_lines=len(lines), protected_lines=sum(_important(l) for l in lines))
        return cleaned, meta
    keep = [False] * len(lines)
    in_tb = False
    for i, l in enumerate(lines):
        if l.startswith("Traceback") or l.lstrip().startswith("Traceback ("):
            in_tb = True
        if in_tb:
            keep[i] = True
            if l and not l[0].isspace() and not l.startswith("Traceback"):
                in_tb = False  # the exception line closes the block (kept)
        if _important(l):
            keep[i] = True
    for i in range(min(HEAD, len(lines))):
        keep[i] = True
    for i in range(max(0, len(lines) - TAIL), len(lines)):
        keep[i] = True
    out, i, n = [], 0, len(lines)
    prot = 0
    while i < n:
        l = lines[i]
        if not keep[i]:
            j = i
            while j < n and not keep[j]:
                j += 1
            seg = [x for x in lines[i:j] if x.strip()]
            if seg:  # collapse runs that differ only in numbers, else mark the omission
                groups = []
                for x in seg:
                    k = NUM.sub("#", x.strip())
                    if groups and groups[-1][0] == k:
                        groups[-1][2] += 1
                    else:
                        groups.append([k, x, 1])
                if len(groups) <= 3:
                    for _, first, c in groups:
                        out.append(first + (f"   [x{c} similar lines]" if c > 1 else ""))
                else:
                    out.append(f"[... {len(seg)} lines omitted; full output stored, see pointer below ...]")
            i = j
            continue
        if not l.strip() and out and not out[-1].strip():
            i += 1
            continue
        if _important(l):
            prot += 1
        out.append(l)
        i += 1
    body = "\n".join(out)
    if len(body) > limit * 2:  # hard cap 2 x limit (= the router's old tail clip at limit 3000)
        if len(out) * LINE_MAX >= limit * 4:  # enough lines: choose lines by priority
            body = _fit(out, limit * 2)
        else:  # a few giant lines (minified JSON, one-line logs): line clipping would keep almost nothing
            body = body[:limit] + "\n[... middle of the compressed output omitted; full output stored ...]\n" + body[-limit:]
    if store is not None:
        sha = hashlib.sha256((text or "").encode("utf-8", "replace")).hexdigest()[:12]
        p = pathlib.Path(store) / f"{sha}.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            p.write_text(text or "", encoding="utf-8", errors="replace")
        meta["stored"] = str(p)
        shown = f"{pointer_prefix}{p.name}" if pointer_prefix is not None else p.as_posix()
        body += f"\n[{label}: {len(lines)} lines, {len(text or ''):,} chars, compressed to the lines above. Full output: {shown}]"
    meta.update(kept_chars=len(body), kept_lines=body.count("\n") + 1, protected_lines=prot)
    return body, meta


def preserved(original, compressed):
    """Fraction of the original's evidence lines (errors, warnings, locations, summaries) present verbatim in the compressed text."""
    ev = [l.strip() for l in _clean(original) if l.strip() and _important(l)]
    if not ev:
        return 1.0
    have = set(x.strip() for x in compressed.split("\n"))
    return sum(1 for l in ev if l in have) / len(ev)
