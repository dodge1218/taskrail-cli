#!/usr/bin/env python3
"""Release verification for TaskRail. Builds the sdist and wheel, installs them into FRESH virtualenvs and
checks the installed product (not the source tree): install footprint, entry points, a smoke flow, credential
isolation and budget enforcement. Makes no model or network call except pip fetching build tools.

    python scripts/release_check.py [--keep] [--audit]

Exit code 0 only if every check passes. --audit also runs pip-audit against the installed environment.
"""
from __future__ import annotations

import argparse, json, os, pathlib, shutil, subprocess, sys, tarfile, tempfile, zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS: list[tuple[str, bool, str]] = []

SECRETS = {"OPENAI_API_KEY": "sk-FAKE-release-check-0001", "ANTHROPIC_API_KEY": "sk-ant-FAKE-release-check-0002",
           "GEMINI_API_KEY": "fake-gemini-0003", "MY_SERVICE_TOKEN": "fake-token-0004",
           "GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_CLOUD_PROJECT": "fake-project-0005"}
PROBE = ("import json, os\n"
         "names = %r\n"
         "print(json.dumps({'leaked': [n for n in names if os.environ.get(n)]}))\n") % (sorted(SECRETS),)


def record(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""), flush=True)
    return ok


def run(argv, cwd=None, env=None, timeout=600, input=None):
    p = subprocess.run([str(a) for a in argv], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, input=input)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def venv(path):
    subprocess.run([sys.executable, "-m", "venv", str(path)], check=True)
    b = pathlib.Path(path) / ("Scripts" if os.name == "nt" else "bin")
    return b, b / ("python.exe" if os.name == "nt" else "python")


def exe(bindir, name):
    return bindir / (name + (".exe" if os.name == "nt" else ""))


def clean_env(extra=None):
    env = {k: v for k, v in os.environ.items() if k not in SECRETS}
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra or {})
    return env


REQUIRED_EVIDENCE = ["windows", "linux-host-a", "linux-host-b"]  # a release needs verified execution on Windows AND Linux (see docs/COMPATIBILITY.md)


def platform_evidence():
    """RELEASE BLOCKER: recorded results of scripts/mcp_conformance.py and scripts/portability_probe.py on every required platform, no FAIL.
    Only meaningful from a source checkout (the evidence lives in docs/); a wheel-only run skips it."""
    d = pathlib.Path(__file__).resolve().parent.parent / "docs" / "evidence"
    if not d.is_dir():
        return
    for plat in REQUIRED_EVIDENCE:
        for kind in ("mcp", "portability"):
            f = d / f"{plat}-{kind}.json"
            try:
                rows = json.loads(f.read_text(encoding="utf-8"))["results"]
                ok = bool(rows) and not [r for r in rows if r.get("status") == "FAIL" or r.get("ok") is False]
                detail = f"{len(rows)} checks"
            except (OSError, ValueError, KeyError):
                ok, detail = False, "evidence file missing or unreadable"
            record(f"platform evidence: {plat} {kind}", ok, detail)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--keep", action="store_true"); ap.add_argument("--audit", action="store_true")
    args = ap.parse_args()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="taskrail-release-"))
    try:
        check(tmp, args)
    finally:
        if not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)
    platform_evidence()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} checks passed" + (" - FAILED: " + ", ".join(r[0] for r in bad) if bad else ""))
    return 1 if bad else 0


def check(tmp, args):
    # 1. build from a pristine copy of tracked sources (no stray untracked or ignored files)
    src = tmp / "src"
    g = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True)
    if g.returncode == 0:
        files = [f for f in g.stdout.split("\n") if f]
    else:  # not a git checkout (e.g. an unpacked sdist): take everything except local build state
        skip = {".venv", ".git", "dist", "build", "__pycache__", ".taskrail", ".github"}
        files = [str(p.relative_to(ROOT)).replace(os.sep, "/") for p in ROOT.rglob("*")
                 if p.is_file() and not (skip & set(p.relative_to(ROOT).parts)) and not p.name.endswith((".pyc", ".egg-info"))]
    for f in files:
        if (ROOT / f).is_file():
            (src / f).parent.mkdir(parents=True, exist_ok=True); shutil.copy2(ROOT / f, src / f)
    bbin, bpy = venv(tmp / "builder")
    rc, out = run([bpy, "-m", "pip", "install", "-q", "build"])
    dist = tmp / "dist"
    rc2, out2 = run([bpy, "-m", "build", "--outdir", dist, src]) if rc == 0 else (rc, out)
    wheels, sdists = list(dist.glob("*.whl")), list(dist.glob("*.tar.gz"))
    if not record("build sdist and wheel", rc2 == 0 and len(wheels) == 1 and len(sdists) == 1, out2[-200:] if rc2 else ""):
        return
    whl, sdist = wheels[0], sdists[0]
    names = zipfile.ZipFile(whl).namelist()
    record("wheel ships the example config and no tests/secrets", "taskrail/data/router.example.json" in names
           and not any(n.startswith(("tests/", "bench/")) or n.endswith((".env", ".pem")) for n in names))
    with tarfile.open(sdist) as t:
        snames = t.getnames()
    record("sdist includes license, tests, bench, docs", all(any(n.endswith(x) for n in snames) for x in
           ("LICENSE", "tests/test_cli.py", "bench/run_bench.py", "docs/COMPATIBILITY.md")))

    # 2. clean install of the wheel: no dependencies
    abin, apy = venv(tmp / "wheelenv")
    rc, out = run([apy, "-m", "pip", "install", "-q", whl])
    pkgs = {d["name"].lower() for d in json.loads(run([apy, "-m", "pip", "list", "--format=json"])[1])} - {"pip", "setuptools", "wheel", "pkg-resources"}
    record("wheel installs into a clean venv with zero dependencies", rc == 0 and pkgs == {"taskrail"}, ",".join(sorted(pkgs)))
    record("pip check", run([apy, "-m", "pip", "check"])[0] == 0)
    sbin, spy = venv(tmp / "sdistenv")
    rc, out = run([spy, "-m", "pip", "install", "-q", sdist])
    rc3, out3 = run([spy, "-c", "import importlib.resources as r, taskrail; print(r.files('taskrail').joinpath('data/router.example.json').is_file())"])
    record("sdist installs and ships package data", rc == 0 and rc3 == 0 and out3.strip() == "True", out[-150:] if rc else "")

    # 3. entry points
    env = clean_env()
    for ep in ("taskrail", "taskrail-router", "taskrail-onboard", "taskrail-usage-wrap", "taskrail-audit"):
        rc, out = run([exe(abin, ep), "--help"], env=env, timeout=60)
        record(f"entry point {ep} --help", rc == 0 and "usage" in out.lower())
    # 3b. audit command on a synthetic transcript: runs offline, writes both reports, leaks nothing planted
    tlog = tmp / "audit_in" / "s.jsonl"; tlog.parent.mkdir()
    secret = "sk-FAKE-RELEASECHECK-123456"
    rec = {"type": "assistant", "timestamp": "2026-12-01T00:00:00Z", "requestId": "r1",
           "message": {"id": "m1", "model": "claude-sonnet-5-5", "content": [{"type": "tool_use", "id": "u1", "name": "Bash", "input": {"command": "echo " + secret}}],
                       "usage": {"input_tokens": 5, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 0, "output_tokens": 7}}}
    tlog.write_text(json.dumps(rec) + "\n", encoding="utf8")
    rc, out = run([exe(abin, "taskrail-audit"), str(tlog.parent), "--out", str(tmp / "audit_out")], env=env, timeout=60)
    md, js = tmp / "audit_out" / "audit.md", tmp / "audit_out" / "audit.json"
    clean = md.exists() and js.exists() and secret not in md.read_text(encoding="utf8") + js.read_text(encoding="utf8")
    record("audit: installed command writes reports and leaks no planted secret", rc == 0 and clean, out[-150:] if rc else "")
    rc, out = run([apy, "-c", "import taskrail.mcp_server"], env=env)
    record("mcp server imports", rc == 0, out[-150:])

    # 4. smoke flow on a throwaway project
    proj = tmp / "proj"; proj.mkdir()
    (proj / "ok.txt").write_text("ok\n", encoding="utf-8")
    keyed = {**env, "TASKRAIL_SEAL_KEY": "SYNTHETIC-release-check-key-0001"}  # publishing needs a signed approval
    tr = lambda *a, **k: run([exe(abin, "taskrail"), *a], cwd=proj, env=keyed, timeout=120, **k)
    steps = [("init", ["init", "--name", "demo"], 0),
             ("new", ["new", "say ok", "--deliverable", "ok.txt", "--check-command", f"{sys.executable} -c \"print('ok')\"", "--max-tokens", "1000", "--max-minutes", "5"], 0),
             ("context", ["context", "--repo", "."], 0),
             ("run --dry", ["run", "--dry"], 0),
             ("proof --check-acceptance --strict", ["proof", "--check-acceptance", "--strict"], 0)]
    ok = True
    for label, a, want in steps:
        rc, out = tr(*a)
        ok &= record(f"smoke: taskrail {label}", rc == want, out[-160:].replace("\n", " ") if rc != want else "")
    rc, out = tr("gate", "publish")
    record("smoke: publish gate blocks without approval", rc != 0, f"exit {rc}")
    rc, _ = tr("approve", "--by", "release-check")
    rc2, out2 = tr("gate", "publish")
    record("smoke: publish gate opens after a signed approval of a declared file", rc == 0 and rc2 == 0, out2[-120:].replace("\n", " ") if rc2 else "")

    # 5. config via the installed onboarding command
    home = tmp / "home"; home.mkdir()
    cfgp = home / "router.json"
    rc, out = run([exe(abin, "taskrail-onboard"), "--config", cfgp], env=clean_env({"TASKRAIL_HOME": str(home)}), timeout=180)
    record("onboard creates a config from the packaged example", cfgp.exists(), out[-150:] if not cfgp.exists() else "")

    # 6/7. credential isolation + budget enforcement through the installed router
    probe = tmp / "probe.py"; probe.write_text(PROBE, encoding="utf-8")
    task = tmp / "task.md"; task.write_text("Reply OK.\n", encoding="utf-8")
    lane = lambda **k: {"kind": "cli", "cmd": [sys.executable, str(probe)], **k}
    cfg = {"spend_log": "spend.jsonl", "usd_per_1m": {}, "tiers": {},
           "accounts": {"sub": lane(limit="requests_per_day", cap=2),
                        "paid": lane(paid=True, allow_paid_wrapper=True, credit_usd=0.10, usd_per_request=0.04, spend_log="paid.jsonl"),
                        "paid2": lane(paid=True, allow_paid_wrapper=True, credit_usd=5.0, usd_per_request=0.04, spend_log="paid2.jsonl")}}
    cfgp = home / "iso.json"; cfgp.write_text(json.dumps(cfg), encoding="utf-8")
    renv = clean_env({**SECRETS, "TASKRAIL_HOME": str(home)})
    rt = lambda acct: run([exe(abin, "taskrail-router"), "--config", cfgp, "--task", task, "--root", proj, "--account", acct], env=renv, timeout=120)
    rc, out = rt("sub")
    record("isolation: secrets and cloud-billing switches are absent in a subscription worker", rc == 0 and '"leaked": []' in out, out[-200:])
    rc, out = rt("sub"); rc3, out3 = rt("sub")
    record("budget: requests/day cap stops the 3rd call (exit 3)", rc == 0 and rc3 == 3 and "STOPPED" in out3, f"exit {rc3}: {out3[-120:]}")
    rt("paid"); rt("paid")
    rc, out = rt("paid")
    record("budget: paid-lane dollar cap stops before overspend (exit 3)", rc == 3 and "budget" in out, out[-150:])
    rt("paid2")
    led = home / "paid2.jsonl"
    with open(led, "a", encoding="utf-8", newline="") as f:
        f.write("232}\n")  # a torn record
    rc, out = rt("paid2")
    record("ledger: a malformed record blocks paid calls (not skipped silently)", rc == 3 and "malformed" in out, out[-150:])
    q = led.with_name(led.name + ".quarantine.jsonl")
    record("ledger: the malformed record is preserved in quarantine", q.exists() and "232}" in q.read_text(encoding="utf-8"))
    rc, out = run([apy, "-m", "taskrail.ledgerio", "accept", led, "--note", "release check: synthetic tear", "--haircut-usd", "0.50"], env=renv)
    rc2, out2 = rt("paid2")
    record("ledger: accept with a note unblocks and counts the haircut", rc == 0 and rc2 == 0, (out + out2)[-150:])
    api = {"spend_log": "api.jsonl", "usd_per_1m": {"gpt-5.4-mini": {"in": 0.75, "cached": 0.075, "out": 4.5}}, "tiers": {"cheap": "gpt-5.4-mini"}, "default_account": "main",
           "accounts": {"main": {"api_key_env": "OPENAI_API_KEY", "limit": "usd", "credit_usd": 0.0001}}}
    apip = home / "api.json"; apip.write_text(json.dumps(api), encoding="utf-8")
    rc, out = run([exe(abin, "taskrail-router"), "--config", apip, "--task", task, "--root", proj, "--tier", "cheap"], env=renv, timeout=120)
    record("budget: API account over its credit stops BEFORE any network call", rc != 0 and ("exhausted" in out or "STOPPED" in out), out[-160:].replace("\n", " "))
    fakes = [v for v in SECRETS.values() if "fake" in v.lower()]  # not "true": that string appears in any JSON
    leaked = [p.name for p in home.rglob("*") if p.is_file() and any(v in p.read_text(encoding="utf-8", errors="ignore") for v in fakes)]
    record("isolation: no secret value appears in any ledger, route log or state file", not leaked, ",".join(leaked))

    if args.audit:
        rc, _ = run([apy, "-m", "pip", "install", "-q", "pip-audit"])
        rc, out = run([apy, "-m", "pip_audit", "--skip-editable", "--local"], timeout=300)
        record("pip-audit on the installed environment", rc == 0, out[-200:].replace("\n", " "))


if __name__ == "__main__":
    sys.exit(main())
