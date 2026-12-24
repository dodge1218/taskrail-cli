"""Task priority classes: spend less on basic tasks. Deterministic, standard library only, no model call.

A router config may carry a `task_classes` section:

  "task_classes": {
    "default": "standard",
    "classes": {
      "routine":  {"tier": "cheap", "effort": "none", "max_turns": 12, "read_only": true, "escalate_tier": "mid"},
      "basic":    {"tier": "cheap", "effort": "none", "max_turns": 12, "max_output_tokens": 2000},
      "standard": {"tier": "cheap", "effort": "low"},
      "intense":  {"tier": "mid",   "effort": "medium", "max_turns": 40}
    },
    "rules": [
      {"class": "intense", "if_any": ["refactor", "migrat", "concurren", "security"]},
      {"class": "basic", "if_any": ["rename", "typo", "docstring", "format"], "max_task_chars": 1500}
    ]
  }

Resolution order, first match wins:
  1. --tier / --effort / --max-turns given on the command line are never overridden;
  2. a `priority: basic|standard|intense` line in the task file's first 10 lines (the author knows best);
  3. --task-class NAME on the command line;
  4. the rules, in order (case-insensitive substring match on the task text; optional max_task_chars);
  5. "default".
A class may also set `read_only: true` (write_file is refused; shell commands are NOT sandboxed, so this is a guard
against accidental edits, not a security boundary) and `escalate_tier` (used when the router is given --accept-cmd
and the check fails: the task is rerun once on that tier).
Without a `task_classes` section nothing changes: tier cheap, effort low, as before.
"""
from __future__ import annotations

import re

HEADER = re.compile(r"^\s*(?:priority|task[-_ ]class)\s*:\s*([A-Za-z_-]+)\s*$", re.I | re.M)
FALLBACK = {"tier": "cheap", "effort": "low"}


def classify(task_text, section, requested=None):
    """-> (class name or None, reason)."""
    if not section:
        return None, "no task_classes in config"
    classes = section.get("classes") or {}
    head = "\n".join(task_text.splitlines()[:10])
    m = HEADER.search(head)
    if m and m.group(1).lower() in classes:
        return m.group(1).lower(), "task file header"
    if requested and requested != "auto":
        if requested not in classes:
            raise SystemExit(f"unknown task class {requested!r}; known: {', '.join(classes)}")
        return requested, "--task-class"
    low = task_text.lower()
    for i, r in enumerate(section.get("rules") or []):
        if r.get("class") not in classes:
            continue
        if r.get("max_task_chars") is not None and len(task_text) > r["max_task_chars"]:
            continue
        words = [w.lower() for w in r.get("if_any") or []]
        if not words or any(w in low for w in words):
            hit = next((w for w in words if w in low), "(no words)")
            return r["class"], f"rule {i}: {hit!r}"
    d = section.get("default")
    return (d, "default") if d in classes else (None, "no rule matched and no default")


def apply(a, cfg, task_text):
    """Fill a.tier / a.effort / a.max_turns / max-output from the task class where the caller left them unset.
    Returns a decision record for logs."""
    section = cfg.get("task_classes") if cfg else None
    cls, why = classify(task_text, section, getattr(a, "task_class", None))
    spec = dict(FALLBACK)
    if cls:
        spec.update((section.get("classes") or {}).get(cls) or {})
    applied = {}
    for field, key in (("tier", "tier"), ("effort", "effort"), ("max_turns", "max_turns")):
        if getattr(a, field, None) is None:
            val = spec.get(key, {"max_turns": 30}.get(key))
            setattr(a, field, val)
            applied[field] = val
    if spec.get("read_only") and getattr(a, "read_only", None) is None:
        a.read_only = True
        applied["read_only"] = True
    if spec.get("escalate_tier"):
        a.class_escalate = spec["escalate_tier"]
        applied["escalate_tier"] = spec["escalate_tier"]
    if cls and spec.get("max_output_tokens") and getattr(a, "max_output_tokens", None) is None:
        a.max_output_tokens = spec["max_output_tokens"]
        applied["max_output_tokens"] = spec["max_output_tokens"]
    return {"task_class": cls, "reason": why, "applied": applied}
