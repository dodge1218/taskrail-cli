"""Classify today's sessions by actual TaskRail use (tool calls), not system-prompt mentions."""
import json, glob, os, re, collections, sys, datetime
import argparse, pathlib
ap = argparse.ArgumentParser(description=__doc__)
ap.add_argument("out", help="output JSON path")
ap.add_argument("--start", required=True, help="UTC window start, YYYY-MM-DDTHH:MM")
ap.add_argument("--end", required=True, help="UTC window end, YYYY-MM-DDTHH:MM")
ap.add_argument("--home", default=str(pathlib.Path.home()), help="dir holding .claude/ and .codex/")
A = ap.parse_args()
HOME = A.home.replace("\\", "/")
LO, HI = A.start, A.end
T0 = datetime.datetime.fromisoformat(LO).replace(tzinfo=datetime.timezone.utc).timestamp()
PAT = {
    "cli": re.compile(r"taskrail(?:\.exe)?\s+(?:new|init|run|proof|review|approve|reject|gate|queue|inspect|checkpoint|context|status|task|adapter|export|github)\b"),
    "state": re.compile(r"\.taskrail[/\\]"),
    "router": re.compile(r"oai_agent\.py|taskrail-router|taskrail\.router"),
    "skill": re.compile(r"task-rails[/\\]SKILL\.md|\"skill\":\s*\"task-rails\"|taskrail-proof-(?:tester|verifier)"),
}
def scan(lines_iter, is_call):
    hits = collections.Counter()
    for line in lines_iter:
        if not is_call(line):
            continue
        for k, p in PAT.items():
            if p.search(line):
                hits[k] += 1
    return hits

res = {"claude": {}, "codex": {}}
for f in glob.glob(HOME + "/.claude/projects/**/*.jsonl", recursive=True):
    if os.path.getmtime(f) < T0:
        continue
    with open(f, encoding="utf-8", errors="replace") as fh:
        h = scan(fh, lambda l: '"tool_use"' in l and '"type":"assistant"' in l and (LO <= (re.search(r'"timestamp":"([^"]{16})', l) or [None, ""])[1] < HI))
    res["claude"][os.path.relpath(f, HOME + "/.claude/projects").replace("\\", "/")] = dict(h)
for f in glob.glob(HOME + "/.codex/sessions/**/*.jsonl", recursive=True) + glob.glob(HOME + "/.codex/archived_sessions/*.jsonl"):
    if os.path.getmtime(f) < T0:
        continue
    with open(f, encoding="utf-8", errors="replace") as fh:
        h = scan(fh, lambda l: ('"function_call"' in l or '"custom_tool_call"' in l or '"local_shell_call"' in l)
                 and (LO <= (re.search(r'"timestamp":"([^"]{16})', l) or [None, ""])[1] < HI))
    res["codex"][os.path.basename(f)[:40]] = dict(h)
json.dump(res, open(A.out, "w"), indent=1)
for side in res:
    used = {k: v for k, v in res[side].items() if v}
    print(side, "total", len(res[side]), "with taskrail tool use", len(used))
    for k, v in sorted(used.items(), key=lambda kv: -sum(kv[1].values()))[:25]:
        print("  ", k[:75], v)
