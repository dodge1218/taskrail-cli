"""Classify each rollout of a run as orchestrator / subagent / worker from its own user messages (run on the host).

python3 roles.py RUN_ID  ->  runs/<RUN_ID>.roles.json
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run  # noqa: E402


def main(run_id):
    rec = json.load(open(os.path.join(run.RUNS, f"{run_id}.json")))
    names = {c["rollout"] for c in rec["calls"]}
    out = {}
    for f in run.rollouts(rec["t0"]):
        b = os.path.basename(f)
        if b not in names:
            continue
        text = run.parse_rollout(f)[2]
        out[b] = "worker" if "RUNTAG" in text else "subagent" if "Subagent Context" in text else "orchestrator"
    json.dump(out, open(os.path.join(run.RUNS, f"{run_id}.roles.json"), "w"), indent=1)
    print(json.dumps(out))


if __name__ == "__main__":
    main(sys.argv[1])
