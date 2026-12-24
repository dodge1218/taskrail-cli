"""One-command offline evidence replay (no model, no network, no OpenClaw needed).

    python examples/finops_bench/harness/replay.py

1. Re-verifies every benchmark run: rebuilds its final workspace (frozen fixture + the run's saved deliverables in
   finals/RUN), runs the hidden acceptance checks, and compares the verdict with the one recorded during the run.
2. Recomputes all metrics and the six figures from the raw run records into a temporary directory and checks that
   the per-arm summary matches results/summary.json.
Exit 0 only if everything matches.
"""
import json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def main():
    ok = True
    print(f"{'run':10} {'recorded':9} {'replayed':9} failing checks")
    with tempfile.TemporaryDirectory() as tmp:
        for run in sorted(os.listdir(os.path.join(ROOT, "finals"))):
            rec = json.load(open(os.path.join(ROOT, "runs", run + ".json")))
            ws = os.path.join(tmp, run)
            shutil.copytree(os.path.join(ROOT, "fixture"), ws)
            for item in os.listdir(os.path.join(ROOT, "finals", run)):
                src, dst = os.path.join(ROOT, "finals", run, item), os.path.join(ws, item)
                if os.path.isdir(src):
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                else:
                    shutil.copy(src, dst)
            p = subprocess.run([sys.executable, os.path.join(ROOT, "hidden", "check.py"), ws], capture_output=True, text=True)
            res = json.loads(p.stdout.strip().splitlines()[-1])
            replayed = all(v["pass"] for v in res.values())
            match = replayed == rec["verified_complete"]
            ok &= match
            bad = {k: v["reason"][:60] for k, v in res.items() if not v["pass"]}
            print(f"{run:10} {str(rec['verified_complete']):9} {str(replayed):9} {bad or ''}{'' if match else '  <-- MISMATCH'}")
        out = os.path.join(tmp, "results")
        subprocess.run([sys.executable, os.path.join(HERE, "analyze.py"), os.path.join(ROOT, "runs"), out], check=True, capture_output=True)
        new = json.load(open(os.path.join(out, "summary.json")))["arms"]
        old = json.load(open(os.path.join(ROOT, "results", "summary.json")))["arms"]
        same = new == old
        ok &= same
        print("\nper-arm summary recomputed from raw run records:", "matches results/summary.json" if same else "DIFFERS")
        for a, v in new.items():
            print(f"  {a}: verified {v['verified']}/{v['n']}, processed tokens per verified workflow {v['processed_per_verified_workflow']}, "
                  f"human interventions {v['human_interventions_total']}, false 'done' claims {v['false_done_claims_total']}/{v['done_claims_total']}")
        print(f"  figures regenerated in {out} (deleted on exit); committed copies are in results/")
    print("\nREPLAY", "OK" if ok else "FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
