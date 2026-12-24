"""Verification profiles: small, deterministic checks of the UNDERLYING outcome (stdlib only).

One interface, nine profiles. A profile is `run(root, args) -> Result` plus a declaration of what it verifies,
the evidence it needs, its limits and when independent judgment is still required. A profile may answer
`inconclusive`; it never turns missing evidence into a pass, and a process exit code is never evidence of a correct outcome.

Use in a task: --check 'profile:NAME:{"arg": ...}'  (JSON args). `taskrail verify profiles` lists the declarations.
These profiles recompute from primary data; they do not decide ground truth for work whose success cannot be expressed
as a computation (then the profile says so and the contract should require L2/L3/L4 review).
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import shlex
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from . import boundary

PASS, FAIL, INCONCLUSIVE = "pass", "fail", "inconclusive"
REGISTRY: dict[str, dict[str, Any]] = {}


def result(status: str, reason: str, **evidence: Any) -> dict[str, Any]:
    return {"status": status, "reason": reason, "evidence": evidence}


def profile(name: str, verifies: str, evidence: str, limits: str, judgment: str):
    def deco(fn: Callable[[Path, dict[str, Any]], dict[str, Any]]):
        REGISTRY[name] = {"fn": fn, "verifies": verifies, "evidence_required": evidence, "limitations": limits, "needs_judgment_when": judgment}
        return fn
    return deco


def _path(root: Path, rel: str) -> Path | None:
    base = Path(root).resolve()
    p = (base / rel).resolve()
    try:
        p.relative_to(base)
    except ValueError:
        return None  # profiles read only inside the workspace
    return p


def _rows(p: Path) -> list[dict[str, Any]]:
    if p.suffix == ".json":
        v = json.loads(p.read_text(encoding="utf-8"))
        return v if isinstance(v, list) else v.get("rows", [])
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _num(x: Any) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def run(root: Path, check: dict[str, Any]) -> dict[str, Any]:
    name = check.get("profile")
    if name not in REGISTRY:
        return {"name": check.get("name") or f"profile:{name}", "type": "profile", "status": "fail", "reason": f"unknown profile {name!r}"}
    t0 = time.monotonic()
    try:
        r = REGISTRY[name]["fn"](Path(root), check.get("args") or {})
    except Exception as exc:  # a profile reads files the worker wrote: no content of theirs may crash verify
        r = result(INCONCLUSIVE, f"profile could not run: {type(exc).__name__}: {str(exc)[:160]}")
    return {"name": check.get("name") or f"profile:{name}", "type": "profile", "profile": name, "status": r["status"], "reason": r["reason"],
            "evidence": r["evidence"], "seconds": round(time.monotonic() - t0, 3)}


# 1 software regression -----------------------------------------------------------------------------------------
@profile("tests", "a test command ran AND executed at least min_tests tests", "command output", "does not judge test quality or coverage; exit 0 with zero tests is not a pass",
         "tests are weak, flaky, or were edited by the worker (compare against the frozen contract / protected files)")
def p_tests(root, a):
    from .shell import run_check  # the check role's environment (no signing key, marked context) and the shared shell choice
    p, _sh = run_check(a["command"], cwd=root, timeout=float(a.get("timeout", 900)))
    out = (p.stdout or "") + (p.stderr or "")
    m = re.search(r"Ran (\d+) tests?", out) or re.search(r"(\d+) passed", out)
    n = int(m.group(1)) if m else None
    if p.returncode != 0:
        return result(FAIL, f"test command exited {p.returncode}", tests=n)
    if n is None:
        return result(INCONCLUSIVE, "exit 0 but the output does not show how many tests ran")
    if n < int(a.get("min_tests", 1)):
        return result(FAIL, f"only {n} tests ran (expected at least {a.get('min_tests', 1)})", tests=n)
    return result(PASS, f"{n} tests ran and the command exited 0", tests=n)


# 2 exact-commit CI -----------------------------------------------------------------------------------------------
def _gh_json(args: list[str]) -> Any:
    """Output of one `gh` query as JSON, or None. TaskRail's own call (an argument list, no shell): it keeps the user's
    GitHub login but, like every launched process, never the signing key."""
    try:
        out = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                             env=boundary.child_env("check", scrub_secrets=False))
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout)
    except ValueError:
        return None


def ci_runs_live(repo: str, sha: str) -> list[dict[str, Any]] | None:
    """Runs for the commit with their jobs, asked from the CI provider. `gh run list` has no jobs field, so the jobs of
    each run come from `gh run view`. None when any query fails: a partial answer is never used."""
    runs = _gh_json(["run", "list", "-R", repo, "--commit", sha, "--limit", "100", "--json", "databaseId,headSha,conclusion,status"])
    if not isinstance(runs, list):
        return None
    for r in runs:
        if not isinstance(r, dict):
            return None
        if r.get("headSha") != sha:
            continue
        view = _gh_json(["run", "view", str(r.get("databaseId")), "-R", repo, "--json", "jobs"])
        if not isinstance(view, dict) or not isinstance(view.get("jobs"), list):
            return None
        r["jobs"] = view["jobs"]
    return runs


@profile("ci_commit", "every job of the CI run for EXACTLY this commit concluded success", "the CI provider's answer for the commit (repo=, asked live with the gh CLI), or a saved run list in the workspace (runs_json=)",
         "trusts the CI provider's report; a green run proves only what that workflow tests. A saved run list is a workspace file: like any file the worker can write it is not independent evidence, and the result says which source was used",
         "the workflow does not cover the changed code, jobs were skipped on purpose, or the result came from a saved file the worker could have written")
def p_ci(root, a):
    sha = a["sha"]
    saved = bool(a.get("runs_json"))
    if saved:
        p = _path(root, a["runs_json"])
        try:
            runs = json.loads(p.read_text(encoding="utf-8")) if p and p.is_file() else None
        except ValueError:
            runs = None
    elif a.get("repo"):
        runs = ci_runs_live(str(a["repo"]), sha)
    else:
        return result(INCONCLUSIVE, "ci_commit needs repo (OWNER/NAME, queried live) or runs_json")
    if not isinstance(runs, list) or not all(isinstance(r, dict) for r in runs):
        return result(INCONCLUSIVE, "could not read CI results")
    exact = [r for r in runs if r.get("headSha") == sha]
    if not exact:
        other = sorted({str(r.get("headSha"))[:7] for r in runs})
        return result(INCONCLUSIVE if not runs else FAIL, f"no CI run for commit {sha[:7]}" + (f" (runs exist only for {', '.join(other)}: stale evidence)" if runs else " yet"))
    bad = [r for r in exact if r.get("status") != "completed" or any(j.get("conclusion") != "success" for j in r.get("jobs", [])) or r.get("conclusion") != "success"]
    if bad:
        return result(FAIL, f"{len(bad)} CI run(s) for {sha[:7]} are not fully successful", runs=len(exact))
    need = int(a.get("expect_jobs", 0))
    jobs = max(len(r.get("jobs", [])) for r in exact)
    if need and jobs < need:
        return result(INCONCLUSIVE, f"only {jobs} jobs reported, expected {need}")
    if not saved and min(len(r.get("jobs", [])) for r in exact) == 0:
        return result(INCONCLUSIVE, "a CI run for this commit reports no jobs, so there is nothing to confirm")
    if a.get("require_live") is True and saved:
        return result(INCONCLUSIVE, f"the saved run list says the jobs for {sha[:7]} succeeded, but this contract requires the CI provider's own answer (require_live); use repo=",
                      jobs=jobs, source="saved file (workspace, not independent)")
    return result(PASS, f"all jobs of the run for exactly {sha[:7]} succeeded", jobs=jobs, source="saved file (workspace, not independent)" if saved else "gh (live)")


# 3 numerical recomputation -----------------------------------------------------------------------------------
@profile("numeric_recompute", "a reported statistic equals the same statistic recomputed from the raw data (within tolerance) over the expected number of rows", "raw data file and the reported value",
         "checks arithmetic against the data you point at, not whether the data are the right data", "the statistic is not a plain mean/sum/min/max/median/count, or the raw data are themselves suspect")
def p_numeric(root, a):
    raw, rep = _path(root, a["raw"]), _path(root, a["reported"])
    if not raw or not raw.is_file() or not rep or not rep.is_file():
        return result(INCONCLUSIVE, "raw data or reported file is missing")
    rows = _rows(raw)
    vals = [_num(r.get(a["column"])) for r in rows]
    good = [v for v in vals if v is not None]
    if a.get("expected_rows") and len(rows) != int(a["expected_rows"]):
        return result(FAIL, f"raw data has {len(rows)} rows, expected {a['expected_rows']} (incomplete)", rows=len(rows))
    if len(good) != len(vals):
        return result(FAIL, f"{len(vals) - len(good)} raw values are missing, NaN or non-numeric", rows=len(rows))
    fn = {"mean": statistics.fmean, "sum": math.fsum, "min": min, "max": max, "median": statistics.median, "count": len}.get(a.get("stat", "mean"))
    if not fn or not good:
        return result(INCONCLUSIVE, "unsupported statistic or no data")
    mine = float(fn(good))
    rv = json.loads(rep.read_text(encoding="utf-8"))
    for k in str(a["reported_key"]).split("."):
        rv = rv[k]
    theirs = _num(rv)
    if theirs is None:
        return result(FAIL, "reported value is missing or not a finite number")
    tol = float(a.get("tolerance", 1e-9))
    if abs(mine - theirs) > tol * max(1.0, abs(mine)):
        return result(FAIL, f"reported {theirs} but recomputing from the raw data gives {mine}", recomputed=mine, reported=theirs)
    return result(PASS, f"reported {a.get('stat', 'mean')} matches the recomputation from {len(good)} raw values", recomputed=mine)


# 4 simulation / output completeness ---------------------------------------------------------------------------
@profile("outputs_complete", "every expected output exists, is non-empty, parses, and holds no NaN/error marker", "a directory of outputs plus the expected count or id list",
         "completeness is not scientific correctness; it catches missing or corrupt outputs, not wrong physics", "outputs exist and are finite but the science needs domain review")
def p_complete(root, a):
    d = _path(root, a["dir"])
    if not d or not d.is_dir():
        return result(INCONCLUSIVE, "output directory is missing")
    files = sorted(d.glob(a.get("pattern", "*")))
    expected = a.get("expected")
    ids = expected if isinstance(expected, list) else None
    n_exp = len(ids) if ids is not None else int(expected or 0)
    if not n_exp:
        return result(INCONCLUSIVE, "no expected output count or list was declared")
    if ids is not None:
        missing = [i for i in ids if not any(i in f.name for f in files)]
    else:
        missing = [] if len(files) >= n_exp else [f"{n_exp - len(files)} output(s)"]
    if missing:
        listed = f": {', '.join(map(str, missing[:5]))}" if ids is not None else ""
        return result(FAIL, f"only {len(files)} of {n_exp} expected outputs found{listed}", found=len(files), expected=n_exp)
    bad = []
    for f in files:
        t = f.read_text(encoding="utf-8", errors="replace") if f.stat().st_size else ""
        if not t.strip() or re.search(r"\b(nan|inf|infinity|traceback|error)\b", t, re.I) and not a.get("allow_markers"):
            bad.append(f.name)
    if bad:
        return result(FAIL, f"{len(bad)} output(s) are empty or contain NaN/Inf/error markers: {', '.join(bad[:5])}", found=len(files), expected=n_exp)
    return result(PASS, f"{len(files)} outputs present, non-empty and clean (expected {n_exp})", found=len(files))


# 5 reconciliation -------------------------------------------------------------------------------------------
@profile("reconcile", "an export contains exactly the source records (key set and chosen fields)", "source and exported tables (CSV/JSON)",
         "compares what you name; fields not listed are not compared", "the source is not authoritative or transformations are intentionally lossy")
def p_reconcile(root, a):
    s, e = _path(root, a["source"]), _path(root, a["export"])
    if not s or not e or not s.is_file() or not e.is_file():
        return result(INCONCLUSIVE, "source or export file is missing")
    key, cols = a["key"], a.get("fields", [])
    src = {str(r.get(key)): r for r in _rows(s)}
    exp = {str(r.get(key)): r for r in _rows(e)}
    miss, extra = sorted(set(src) - set(exp)), sorted(set(exp) - set(src))
    diff = [k for k in set(src) & set(exp) if any(str(src[k].get(c)) != str(exp[k].get(c)) for c in cols)]
    if miss or extra or diff:
        return result(FAIL, f"export differs from source: {len(miss)} missing, {len(extra)} extra, {len(diff)} changed", missing=miss[:5], extra=extra[:5], changed=sorted(diff)[:5])
    return result(PASS, f"{len(src)} records reconcile on key {key!r} and {len(cols)} field(s)")


# 6 artifact integrity ---------------------------------------------------------------------------------------
@profile("artifact", "files exist, meet a minimum size, parse, and match expected hashes", "the files, optional sha256 values",
         "proves integrity, not that the content is right", "content quality matters (use L2 review)")
def p_artifact(root, a):
    for item in a["files"]:
        spec = {"path": item} if isinstance(item, str) else item
        p = _path(root, spec["path"])
        if not p or not p.is_file():
            return result(FAIL, f"missing artifact: {spec['path']}")
        if p.stat().st_size < int(spec.get("min_bytes", 1)):
            return result(FAIL, f"artifact too small: {spec['path']}")
        if spec.get("sha256") and hashlib.sha256(p.read_bytes()).hexdigest() != spec["sha256"]:
            return result(FAIL, f"hash mismatch: {spec['path']}")
        if p.suffix == ".json":
            json.loads(p.read_text(encoding="utf-8"))
    return result(PASS, f"{len(a['files'])} artifact(s) present and intact")


# 7 research claims and sources ------------------------------------------------------------------------------
@profile("sources", "each claim's quoted evidence appears verbatim (whitespace-normalised) in the cached source it cites", "claims JSON: [{claim, source (cached file), quote}]",
         "verifies the quote exists, NOT that it supports the claim or that the source is reliable", "always for support and reliability: pair with an L2 assessment")
def p_sources(root, a):
    cl = _path(root, a["claims"])
    if not cl or not cl.is_file():
        return result(INCONCLUSIVE, "claims file is missing")
    norm = lambda t: re.sub(r"\s+", " ", t).strip().lower()  # noqa: E731
    bad = []
    claims = json.loads(cl.read_text(encoding="utf-8"))
    if not isinstance(claims, list) or not claims:
        return result(INCONCLUSIVE, "the claims file lists no claims, so nothing was checked")
    for c in claims:
        src = _path(root, c.get("source", ""))
        if not src or not src.is_file():
            bad.append(f"{c.get('claim', '?')[:40]}: source not cached")
        elif not c.get("quote") or norm(c["quote"]) not in norm(src.read_text(encoding="utf-8", errors="replace")):
            bad.append(f"{c.get('claim', '?')[:40]}: quote not found in source")
    return result(FAIL, f"{len(bad)} claim(s) not attributable: {'; '.join(bad[:3])}") if bad else result(PASS, "every quote is present in its cited source (support not judged)")


# 8 long-running jobs / checkpoints --------------------------------------------------------------------------
@profile("checkpoint", "a long job finished every planned step, with no failed steps and a recent final marker", "a JSON checkpoint {total, completed, failed, finished_at}",
         "trusts the job to write its own checkpoint honestly; combine with outputs_complete to check the data", "the checkpoint writer is the same worker being verified")
def p_checkpoint(root, a):
    p = _path(root, a["file"])
    if not p or not p.is_file():
        return result(INCONCLUSIVE, "checkpoint file is missing")
    c = json.loads(p.read_text(encoding="utf-8"))
    total, done, failed = int(c.get("total", 0)), int(c.get("completed", 0)), int(c.get("failed", 0))
    if total <= 0:
        return result(INCONCLUSIVE, "checkpoint does not declare the planned total")
    if failed or done < total:
        return result(FAIL, f"{done}/{total} steps completed, {failed} failed", completed=done, total=total)
    return result(PASS, f"{done}/{total} steps completed, none failed", completed=done)


# 9 discriminating check (issue #3) ------------------------------------------------------------------------------
_COPY_SKIP = {".git", "__pycache__", ".taskrail", ".pytest_cache", ".mypy_cache"}
_LINK_DIRS = (".venv", "venv", "node_modules")


def _git(root, *args, timeout=60):
    # the workspace controls .git/config and .gitattributes, so git can run workspace-chosen filter commands: it gets the check role's environment (no signing key, no secrets)
    return subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=timeout, env=boundary.child_env("check", scrub_secrets=True))


def _digest(p: Path | None) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p and p.is_file() else None


def _link_dir(src: Path, dst: Path) -> bool:
    """Share a heavy environment directory (.venv, node_modules) with the baseline copy instead of copying it."""
    import os
    try:
        if os.name == "nt":
            return subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)], capture_output=True, timeout=30,
                                  env=boundary.child_env("check", scrub_secrets=True)).returncode == 0
        os.symlink(src, dst, target_is_directory=True)
        return True
    except OSError:
        return False


def _baseline_copy(root: Path, dst: Path, max_files: int) -> int:
    """Copy the workspace (minus .git and caches; environment dirs linked, not copied). Returns files copied, or -1 when over max_files."""
    import os, shutil
    n = 0
    for dp, dns, fns in os.walk(root):
        rel = Path(dp).relative_to(root)
        keep = []
        for d in dns:
            if d in _COPY_SKIP:
                continue
            if rel == Path(".") and d in _LINK_DIRS:
                if not _link_dir(Path(dp) / d, dst / d):
                    keep.append(d)  # could not link: fall back to copying it
                continue
            keep.append(d)
        dns[:] = keep
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for fn in fns:
            n += 1
            if n > max_files:
                return -1
            shutil.copy2(Path(dp) / fn, dst / rel / fn)
    return n


def _unlink_dirs(dst: Path) -> None:
    import os
    for d in _LINK_DIRS:
        q = dst / d
        try:
            if q.is_symlink():
                q.unlink()  # removes the link only
            elif os.name == "nt" and q.is_dir() and getattr(q, "is_junction", lambda: False)():
                os.rmdir(q)  # removes the junction only, never the target (rmdir refuses a real non-empty dir)
        except OSError:
            pass


def _cant_start(rc: int | None, err: str) -> bool:
    low = (err or "").lower()
    return rc == 127 or "is not recognized as an internal or external command" in low or "command not found" in low


@profile("discriminating", "the frozen check FAILS on the baseline version of the deliverable files and PASSES on the completed work, so it demonstrates the change",
         "a git repository, the deliverable paths, the check command and a baseline ref",
         "runs the check twice (cost: one extra check run, no model calls); only the deliverable files are reverted, so a check that depends on other edits can mislead; "
         "expect_baseline=any is for changes that must preserve passing behaviour (refactors), where a passing baseline is correct",
         "the check itself was written by the worker being verified, or the baseline cannot be built in isolation")
def p_discriminating(root, a):
    import tempfile
    command, paths = a.get("command"), a.get("paths") or []
    if not command or not paths:
        return result(INCONCLUSIVE, "needs 'command' and a non-empty 'paths' list")
    expect = a.get("expect_baseline", "fail")
    if expect not in ("fail", "any"):
        return result(INCONCLUSIVE, "expect_baseline must be 'fail' or 'any'")
    root = Path(root).resolve()
    ref = a.get("baseline", "HEAD")
    r = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if r.returncode != 0:
        return result(INCONCLUSIVE, f"baseline {ref!r} is not a commit in a git repository here")
    base_sha = r.stdout.decode().strip()
    top = Path(_git(root, "rev-parse", "--show-toplevel").stdout.decode().strip() or root).resolve()
    rels, digests, changed = [], {}, 0
    for rel in paths:
        p = _path(root, rel)
        if p is None:
            return result(INCONCLUSIVE, f"path {rel!r} is outside the workspace")
        grel = p.relative_to(top).as_posix()
        b = _git(root, "show", f"{base_sha}:{grel}")
        # compare git blob ids, so line-ending conversion (core.autocrlf) is not mistaken for a change
        bb = _git(root, "rev-parse", "--verify", "--quiet", f"{base_sha}:{grel}")
        before = bb.stdout.decode().strip() if bb.returncode == 0 else None
        after = _git(root, "hash-object", f"--path={grel}", str(p)).stdout.decode().strip() if p.is_file() else None
        digests[rel] = {"baseline_blob": before, "after_blob": after, "after_sha256": _digest(p)}
        changed += before != after
        rels.append((rel, grel, b.stdout if b.returncode == 0 else None))
    if not changed:
        return result(FAIL, "no deliverable file differs from the baseline: there is no change for the check to demonstrate",
                      baseline=base_sha, files=digests, verdict="no_change")
    timeout = float(a.get("timeout", 900))
    from .shell import run_check
    t0 = time.monotonic()
    pa, shell_used = run_check(command, cwd=root, timeout=timeout)
    t_after = time.monotonic() - t0
    if _cant_start(pa.returncode, pa.stderr):
        return result(INCONCLUSIVE, "the check command could not be started", shell=shell_used)
    with tempfile.TemporaryDirectory(prefix="taskrail-baseline-") as tmp:
        dst = Path(tmp) / "w"
        try:
            n = _baseline_copy(root, dst, int(a.get("max_files", 20000)))
            if n < 0:
                return result(INCONCLUSIVE, f"workspace has more than {a.get('max_files', 20000)} files; baseline copy skipped",
                              baseline=base_sha, after_rc=pa.returncode)
            sub = root.relative_to(root)  # the check runs at the workspace root in both copies
            for rel, _grel, blob in rels:
                q = dst / sub / rel
                if blob is None:
                    if q.exists():
                        q.unlink()  # the file did not exist at the baseline
                else:
                    q.parent.mkdir(parents=True, exist_ok=True)
                    q.write_bytes(blob)
            t1 = time.monotonic()
            try:
                pb, _ = run_check(command, cwd=dst, timeout=timeout)
                brc, berr, bto = pb.returncode, pb.stderr, False
            except subprocess.TimeoutExpired:
                brc, berr, bto = None, "", True
            t_base = time.monotonic() - t1
        finally:
            _unlink_dirs(dst)
    ev = dict(baseline=base_sha, files=digests, baseline_rc=brc, after_rc=pa.returncode, shell=shell_used,
              after_seconds=round(t_after, 3), baseline_seconds=round(t_base, 3), extra_cost_seconds=round(t_base, 3), expect_baseline=expect)
    if bto or _cant_start(brc, berr):
        return result(INCONCLUSIVE, "the check could not run on the baseline copy" + (" (timed out)" if bto else ""), verdict="inconclusive", **ev)
    if pa.returncode != 0:
        verdict = "regression" if brc == 0 else "not_fixed"
        why = "the check passed on the baseline and FAILS on the completed work (regression)" if brc == 0 else "the check fails on the completed work"
        return result(FAIL, why, verdict=verdict, **ev)
    if brc != 0:
        return result(PASS, "the check fails on the baseline and passes on the completed work: it demonstrates the change", verdict="verified", **ev)
    if expect == "any":
        return result(PASS, "the check passes on both; allowed because expect_baseline=any (behaviour preserved, not demonstrated)", verdict="preserved", **ev)
    return result(FAIL, "the check passes with or without the change, so it proves nothing about it (non-discriminating)", verdict="non_discriminating", **ev)


def parse_check(raw: str) -> dict[str, Any]:
    """'profile:NAME:{json}' -> acceptance check dict."""
    _, name, *rest = raw.split(":", 2) if raw.count(":") >= 1 else (raw, "", "")
    args = json.loads(rest[0]) if rest and rest[0].strip() else {}
    return {"name": f"{name}", "type": "profile", "profile": name, "args": args}


ARGS: dict[str, dict[str, str]] = {
    "tests": {"command": "shell command that runs the tests (required)", "min_tests": "minimum number of tests that must have run (default 1)", "timeout": "seconds (default 900)"},
    "ci_commit": {"sha": "the exact commit (required)", "repo": "OWNER/NAME to query live with the gh CLI (preferred), or", "runs_json": "workspace path of a saved run list: [{headSha, conclusion, status, jobs: [{conclusion}]}]; a file the worker can write, so not independent evidence",
                  "require_live": "true to refuse a pass that comes from a saved file", "expect_jobs": "minimum number of jobs that must have run (default 0)"},
    "numeric_recompute": {"raw": "CSV or JSON rows file (required)", "column": "column to recompute from (required)", "stat": "mean|sum|min|max|median|count (default mean)", "reported": "JSON file holding the reported value (required)",
                          "reported_key": "dotted key of the reported value (required)", "expected_rows": "number of raw rows required", "tolerance": "absolute tolerance (default 1e-9)"},
    "outputs_complete": {"dir": "directory of outputs (required)", "pattern": "glob inside dir (default *)", "expected": "an integer count or a list of file names", "allow_markers": "true to allow words like error/nan in outputs"},
    "reconcile": {"source": "source table, CSV or JSON (required)", "export": "exported table (required)", "key": "key column (required)", "fields": "list of columns that must also match"},
    "artifact": {"files": "list of paths or {path, min_bytes, sha256} objects (required)"},
    "sources": {"claims": "JSON file: [{claim, source, quote}] where source is a cached file (required)"},
    "checkpoint": {"file": "JSON {total, completed, failed} written by the job (required)"},
    "discriminating": {"command": "the frozen check command (required)", "paths": "deliverable files the change consists of (required)",
                       "baseline": "git ref of the original version (default HEAD)", "expect_baseline": "fail (default) or any (behaviour must be preserved)",
                       "timeout": "seconds per run (default 900)", "max_files": "skip the baseline copy above this many files (default 20000)"},
}


def describe() -> list[dict[str, Any]]:
    return [{"name": n, **{k: v for k, v in m.items() if k != "fn"}, "args": ARGS.get(n, {})} for n, m in sorted(REGISTRY.items())]


def quote_cmd(parts: list[str]) -> str:
    return " ".join(shlex.quote(p) for p in parts)
