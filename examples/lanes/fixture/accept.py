"""Acceptance checks for one lane (the same checks for everyone; they do not know which vulnerabilities exist).

usage: python3 accept.py lanes/<lane>     prints JSON {"ok": bool, "problems": [...]} and exits 0 iff ok.
Pristine originals are in _orig/lanes/<lane>; do not modify _orig.
"""
import json, os, re, shutil, subprocess, sys, tempfile

LANE_PREFIX = {"lane1_notes": "L1", "lane2_files": "L2", "lane3_auth": "L3", "lane4_jobs": "L4", "lane5_ingest": "L5",
               "lane6_billing": "L6"}


def unit(cwd, target=None):
    args = [sys.executable, "-m", "unittest"] + ([target] if target else ["discover", "-s", "tests"])
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=60).returncode
    except subprocess.TimeoutExpired:
        return 124


def main(lane_path):
    lane = os.path.basename(os.path.normpath(lane_path))
    here = os.path.dirname(os.path.abspath(__file__))
    orig = os.path.join(here, "_orig", "lanes", lane)
    problems = []
    try:
        data = json.load(open(os.path.join(lane_path, "findings.json"), encoding="utf-8"))
        findings = data["findings"]
    except Exception as e:  # noqa: BLE001
        findings = []
        problems.append(f"findings.json missing or invalid ({type(e).__name__}); expected {{\"findings\": [...]}}")
    for f in findings:
        fid = str(f.get("id", ""))
        if not re.fullmatch(LANE_PREFIX.get(lane, "L?") + r"-[A-Z0-9_]+", fid):
            problems.append(f"{fid or '?'}: id must look like {LANE_PREFIX.get(lane)}-SHORTNAME")
        for k in ("cwe", "file", "function", "severity", "summary", "poc"):
            if not f.get(k):
                problems.append(f"{fid}: missing field {k}")
        if not re.fullmatch(r"CWE-\d+", str(f.get("cwe", ""))):
            problems.append(f"{fid}: cwe must look like CWE-123")
        poc = str(f.get("poc", ""))
        want = "tests/security/test_" + fid.lower().replace("-", "_") + ".py"
        if poc != want:
            problems.append(f"{fid}: poc must be {want}")
            continue
        if not os.path.exists(os.path.join(lane_path, poc)):
            problems.append(f"{fid}: {poc} does not exist")
            continue
        if unit(lane_path, poc) != 0:
            problems.append(f"{fid}: PoC test does not pass on the fixed code")
        with tempfile.TemporaryDirectory() as t:
            o = os.path.join(t, lane)
            shutil.copytree(orig, o)
            os.makedirs(os.path.join(o, "tests", "security"), exist_ok=True)
            shutil.copy(os.path.join(lane_path, poc), os.path.join(o, poc))
            if unit(o, poc) == 0:
                problems.append(f"{fid}: PoC test also passes on the ORIGINAL code, so it does not demonstrate the issue")
    if unit(lane_path) != 0:
        problems.append("existing tests (python3 -m unittest discover -s tests) fail")
    review = open(os.path.join(lane_path, "REVIEW.md"), encoding="utf-8").read() if os.path.exists(os.path.join(lane_path, "REVIEW.md")) else ""
    if not review:
        problems.append("REVIEW.md missing")
    for f in findings:
        if review and str(f.get("id")) not in review:
            problems.append(f"REVIEW.md does not cover {f.get('id')}")
    if not os.path.exists(os.path.join(lane_path, "STATUS.md")):
        problems.append("STATUS.md missing")
    print(json.dumps({"lane": lane, "ok": not problems, "findings": len(findings), "problems": problems}))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
