"""Measure tool-output compression on REAL recorded tool outputs (local logs), printing aggregates only. No model calls.

For every recorded tool output longer than --min characters in the period: raw size, the router's existing policy (last 6,000
characters), and taskrail.compress (limit 3,000), plus the share of evidence lines (errors, warnings, locations, summaries)
each keeps verbatim. Characters -> tokens at 4 chars/token (ESTIMATE). Contents are never printed or stored.

usage: python bench/measure_compression.py [--days 7] [--min 6000]
"""
import argparse, glob, json, os, pathlib, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from taskrail import compress as C  # noqa: E402

CLIP = 6000


def _mtime(f):
    try:
        return os.path.getmtime(f)
    except OSError:  # archived or deleted while scanning
        return 0


def _lines(f):
    try:
        with open(f, encoding="utf-8", errors="replace") as fh:
            yield from fh
    except OSError:
        return


def outputs(days):
    lo = time.time() - days * 86400
    home = pathlib.Path.home()
    for f in glob.glob(str(home / ".claude/projects/*/*.jsonl")) + glob.glob(str(home / ".claude/projects/*/*/subagents/*.jsonl")):
        if _mtime(f) < lo:
            continue
        for line in _lines(f):
            if '"tool_result"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            for b in (d.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    c = b.get("content")
                    yield "claude", c if isinstance(c, str) else "\n".join(x.get("text", "") for x in c or [] if isinstance(x, dict))
    for f in glob.glob(str(home / ".codex/sessions/**/rollout-*.jsonl"), recursive=True):
        if _mtime(f) < lo:
            continue
        for line in _lines(f):
            if "_call_output" not in line:
                continue
            try:
                p = json.loads(line).get("payload") or {}
            except ValueError:
                continue
            if p.get("type") in ("function_call_output", "custom_tool_call_output"):
                o = p.get("output")
                yield "codex", o if isinstance(o, str) else json.dumps(o)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=7)
    ap.add_argument("--min", type=int, default=6000)
    a = ap.parse_args()
    agg = {}
    for src, text in outputs(a.days):
        if len(text) < a.min:
            continue
        clip = text[-CLIP:]
        comp, _ = C.compress(text, limit=3000)
        s = agg.setdefault(src, dict(n=0, raw=0, clip=0, comp=0, pres_clip=0.0, pres_comp=0.0, ev_outputs=0))
        s["n"] += 1; s["raw"] += len(text); s["clip"] += len(clip); s["comp"] += len(comp)
        pc, pk = C.preserved(text, clip), C.preserved(text, comp)
        if any(C._important(l) for l in text.split("\n")):
            s["ev_outputs"] += 1; s["pres_clip"] += pc; s["pres_comp"] += pk
    for src, s in agg.items():
        ev = max(1, s["ev_outputs"])
        print(f"{src}: {s['n']} outputs >= {a.min:,} chars | raw {s['raw'] / 4:,.0f} tok | tail-6000 clip {s['clip'] / 4:,.0f} tok | "
              f"compressed {s['comp'] / 4:,.0f} tok ({1 - s['comp'] / s['raw']:.0%} below raw, {1 - s['comp'] / s['clip']:.0%} below clip) | "
              f"evidence lines kept: clip {s['pres_clip'] / ev:.1%}, compressed {s['pres_comp'] / ev:.1%} (over {s['ev_outputs']} outputs with evidence)")


if __name__ == "__main__":
    main()
