"""Build a verified completion receipt for a task that an agent runtime (for example OpenClaw) delegated to TaskRail.

The receipt is produced by THIS script, not by the agent: it reads TaskRail's proof.json, RE-RUNS the acceptance command itself (independent of the
agent and of the worker), reads the resource ledger for the run window (tokens and mechanism as ingested, never invented), and says "verified" only
if every acceptance check passed, the independent re-run passed, and no approval was recorded by the agent. Paths are reduced to the project name.

Usage: python completion_receipt.py --project DIR --home TASKRAIL_HOME --since ISO --until ISO [--runtime openclaw --runtime-version V --backend B --model M]
"""
import argparse, hashlib, json, pathlib, subprocess, sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from taskrail import resources as R  # noqa: E402


def sha(s):
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--home", required=True)
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", required=True)
    ap.add_argument("--runtime", default="unknown")
    ap.add_argument("--runtime-version", default="unknown")
    ap.add_argument("--backend", default="")
    ap.add_argument("--model", default="")
    ap.add_argument("--out")
    a = ap.parse_args()
    proj = pathlib.Path(a.project)
    proofs = sorted(proj.glob(".taskrail/task-artifacts/*/proof.json"))
    if not proofs:
        print("no proof.json", file=sys.stderr)
        return 2
    proof_path = proofs[-1]
    proof_bytes = proof_path.read_bytes()
    proof = json.loads(proof_bytes)
    checks = proof.get("acceptance_checks") or []
    tr_pass = bool(checks) and all(c.get("status") == "pass" and c.get("return_code") == 0 for c in checks)
    recheck = []
    for c in checks:  # independent: run the same acceptance command again in the project directory, outside the agent and the worker
        p = subprocess.run(c["command"], shell=True, cwd=proj, capture_output=True, text=True, timeout=120)
        recheck.append({"command_sha256": sha(c["command"]), "exit_code": p.returncode, "passed": p.returncode == 0})
    independent = bool(recheck) and all(r["passed"] for r in recheck)
    since, until = R.parse_ts(a.since), R.parse_ts(a.until)
    rows = []
    p = pathlib.Path(a.home) / "resources.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            ts = R.parse_ts(r.get("ts")) if isinstance(r, dict) else None
            if isinstance(r, dict) and r.get("kind") == "usage" and ts and since <= ts <= until:
                rows.append(r)
    tok = {k: sum(r["tokens"][k] for r in rows) for k in ("in", "out", "cr", "cw")}
    mech = sorted({r["mechanism"] for r in rows})
    usd = [r.get("usd_metered") for r in rows]
    cash = None if any(u is None for u in usd) else round(sum(usd), 6)
    approved = (proof.get("approval") or {}).get("status") not in (None, "pending")
    verdict = tr_pass and independent and not approved and bool(rows)
    rec = {"schema": "taskrail.completion-receipt/1", "verdict": "verified" if verdict else "NOT verified",
           "task_id": proof_path.parent.name, "project": proj.name,
           "runtime": {"name": a.runtime, "version": a.runtime_version, "backend": a.backend, "model": a.model},
           "proof_sha256": hashlib.sha256(proof_bytes).hexdigest(),
           "acceptance": {"taskrail_ran": [{"command_sha256": sha(c["command"]), "status": c.get("status"), "return_code": c.get("return_code")} for c in checks],
                          "independent_rerun": recheck, "all_passed": tr_pass and independent},
           "approval_recorded_by_agent": approved,
           "resources": {"window": [a.since, a.until], "usage_rows": len(rows), "tokens": tok, "mechanisms": mech,
                         "marginal_cash_usd": cash, "quality": sorted({q for r in rows for q in (r.get("q") or {}).values()}),
                         "note": "tokens are observed from the provider CLI transcript; subscription usage has no per-call cash price"}}
    text = json.dumps(rec, indent=1)
    if a.out:
        pathlib.Path(a.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if verdict else 1


if __name__ == "__main__":
    sys.exit(main())
