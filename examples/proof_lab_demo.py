"""Zero-cost Proof Lab demonstration: no model, no network, no account. Deterministic.

A scripted "worker" solves three tiny tasks twice: once with the whole project history in its context (baseline) and once with only the
records a keyword retrieval step selects (bounded). Every run goes through the real TaskRail pipeline (init, new, run, proof with an acceptance
check that TaskRail itself executes, then `taskrail-bench record`). Tokens are ESTIMATED as characters/4 of the context handed to the worker,
because there is no model; the task checks are real. One rule is deliberately not retrievable by keyword so the bounded arm fails it:
the demo shows the trade-off, not a free win. It is marked demo=true and excluded from the results tables' evidence classes.

Usage: python examples/proof_lab_demo.py [--out DIR]   (default: a temp dir). Prints the summary table and where the submission was written.
"""
import argparse, json, os, pathlib, subprocess, sys, tempfile

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from taskrail import prooflab as pl  # noqa: E402

ENV = dict(os.environ, PYTHONPATH=str(REPO) + os.pathsep + os.environ.get("PYTHONPATH", ""), PYTHONIOENCODING="utf-8")
PY = sys.executable

RULES = {  # topic -> (rule text, solution source, check source)
    "slug": ("R1 slugs are lower-case, spaces become '-'.", "def slug(s):\n    return s.strip().lower().replace(' ', '-')\n",
             "from solution import slug\nassert slug(' Hello World ') == 'hello-world'\n"),
    "money": ("R2 money is formatted with two decimals and a dollar sign.", "def money(x):\n    return '$%.2f' % x\n",
              "from solution import money\nassert money(3) == '$3.00'\n"),
    "bucket": ("R3 ages under 18 are 'minor'; 18 and over are 'adult'.", "def bucket(a):\n    return 'minor' if a < 18 else 'adult'\n",
               "from solution import bucket\nassert bucket(17) == 'minor' and bucket(18) == 'adult'\n"),
}
NAIVE = {"slug": "def slug(s):\n    return s\n", "money": "def money(x):\n    return str(x)\n", "bucket": "def bucket(a):\n    return 'adult'\n"}
# the task statements name the topic; the 'bucket' rule is written without the word the task uses, so keyword retrieval misses it
TASKS = {"slug": "write slug()", "money": "write money()", "bucket": "write bucket() for customer age groups"}
RULE_TEXT = {"slug": RULES["slug"][0], "money": RULES["money"][0], "bucket": "R3 under 18 counts as minor; otherwise adult."}


def history():
    recs = [f"H{i:03d} unrelated project note {i}: deployment window, meeting notes, ticket triage detail number {i}." for i in range(1, 400)]
    recs += [RULE_TEXT[k] for k in ("slug", "money", "bucket")]
    return recs


def retrieve(task_text, recs):
    words = {w.strip("().,") for w in task_text.lower().split() if len(w.strip("().,")) > 3}
    return [r for r in recs if any(w in r.lower() for w in words)]


def tr(cwd, *args):
    return subprocess.run([PY, "-m", "taskrail.cli", *args], cwd=cwd, env=ENV, capture_output=True, text=True)


def bench(cwd, *args):
    return subprocess.run([PY, "-m", "taskrail.prooflab", *args], cwd=cwd, env=ENV, capture_output=True, text=True)


def one_run(work, out_jsonl, task, arm, recs):
    d = pathlib.Path(work) / f"{task}-{arm}"
    d.mkdir(parents=True)
    ctx = recs if arm == "baseline" else retrieve(TASKS[task], recs)
    visible = RULE_TEXT[task] in ctx
    # the check prints a fixed line instead of a traceback, so its output (and therefore its receipt hash) is identical on every OS and Python version
    body = "".join("    " + ln + "\n" for ln in RULES[task][2].splitlines())
    (d / "check.py").write_text("import sys\ntry:\n" + body + "except AssertionError:\n    print('check failed')\n    sys.exit(1)\nprint('check passed')\n", encoding="utf-8")
    (d / "solver.py").write_text(f"open('solution.py','w').write({(RULES[task][1] if visible else NAIVE[task])!r})\n", encoding="utf-8")
    tr(d, "init", "--name", "demo")
    tr(d, "new", TASKS[task], "--check-command", f'"{PY}" check.py')
    tr(d, "context", "--repo", ".")
    tr(d, "run", "--adapter", "shell", "--command", f'"{PY}" solver.py')
    tr(d, "proof", "--check-acceptance")
    tokens = sum(len(r) for r in ctx) // 4
    r = bench(d, "record", "--run-id", f"{task}.{arm}", "--task", task, "--arm", arm, "--out", str(out_jsonl), "--tokens", str(tokens),
              "--token-quality", "estimated", "--calls", "1", "--cost-quality", "estimated", "--compute-usd", "0")
    if r.returncode:
        raise SystemExit(r.stdout + r.stderr)
    return tokens


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    out = (pathlib.Path(a.out) if a.out else pathlib.Path(tempfile.mkdtemp(prefix="proof-lab-demo-"))).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="plwork-", ignore_cleanup_errors=True) as d:
        return demo(out, pathlib.Path(d))


def demo(out, work):
    jl = out / "runs.jsonl"
    jl.write_text("", encoding="utf-8")
    recs = history()
    for task in TASKS:
        for arm in ("baseline", "bounded"):
            one_run(work, jl, task, arm, recs)
    sub = out / "benchmark.json"
    r = bench(work, "export", str(jl), "--id", "demo-zero-cost", "--evidence-class", "controlled", "--title", "Demonstration: scripted worker, no model (zero cost)",
              "--workload", "Three tiny synthetic tasks solved by a deterministic script; tokens are chars/4 of the context handed to it.", "--domain", "coding",
              "--model", "none (scripted)", "--arm", "baseline=Whole 400-record history in context", "--arm", "bounded=Keyword-retrieved records only",
              "--baseline", "baseline", "--demo", "--created", "2026-12-20", "--out", str(sub),
              "--notes", "Synthetic demonstration of the Proof Lab pipeline; not evidence of savings. Tokens are estimated (chars/4). The bounded arm misses one rule on purpose.")
    print(r.stdout.strip() or r.stderr.strip())
    if r.returncode:
        return r.returncode
    s = json.loads(sub.read_text(encoding="utf-8"))
    print("\n".join(pl._table_one(s)))
    print("submission:", sub)
    return 0


if __name__ == "__main__":
    sys.exit(main())
