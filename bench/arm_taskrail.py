#!/usr/bin/env python3
"""The TaskRail arm: run the SAME inner agent command, but inside a rail (spec, bounded context, token budget, stop
condition, acceptance check, proof packet). Usage:  arm_taskrail.py -- <inner agent argv ...>

The inner agent is what the native arm runs directly, so the only difference between arms is the rail around it.
The inner agent must report usage like any arm (a usage file, or via taskrail-usage-wrap for Codex / Claude Code).
Environment: TASKRAIL_USAGE_FILE (where to write the aggregate usage), BENCH_CHECK_CMD (acceptance check),
BENCH_MAX_TOKENS (budget, default 2000000). Writes the summed usage of all worker runs to $TASKRAIL_USAGE_FILE.
"""
import glob, json, os, pathlib, shlex, subprocess, sys

argv = sys.argv[1:]
if argv[:1] == ["--"]:
    argv = argv[1:]
if not argv:
    sys.exit("usage: arm_taskrail.py -- <inner agent argv ...>")
final_usage = os.environ.get("TASKRAIL_USAGE_FILE")
check = os.environ.get("BENCH_CHECK_CMD", "")
budget = os.environ.get("BENCH_MAX_TOKENS", "2000000")
tr = [sys.executable, "-m", "taskrail.cli"]
env = dict(os.environ)
repo = pathlib.Path(__file__).resolve().parents[1]
if (repo / "taskrail").is_dir():  # running from a source checkout that is not pip-installed: make `-m taskrail.cli` importable from any cwd
    env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")


def step(*a):
    p = subprocess.run(tr + list(a), text=True, capture_output=True, encoding="utf-8", errors="replace", env=env)
    sys.stderr.write(p.stdout[-300:] + p.stderr[-300:])
    return p.returncode


step("init", "--name", "bench")
new = ["new", "Complete the task in the task file.", "--agent-command", (subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)),
       "--max-tokens", budget, "--max-minutes", "30", "--max-no-progress-checkpoints", "2"]
if check:
    new += ["--check-command", check]
step(*new)
step("context", "--repo", ".")
step("run", "--adapter", "shell")
step("proof", "--check-acceptance")
tot = {"input": 0, "cached": 0, "output": 0}
# TaskRail stores each run twice (canonical task-artifacts/ plus a top-level mirror) under the same run-<id> directory name:
# count every run id once, or the totals double.
by_run = {}
for f in glob.glob(os.path.join(".taskrail", "**", "usage.json"), recursive=True):
    by_run.setdefault(pathlib.Path(f).parent.name, f)
files = list(by_run.values())
for f in files:
    try:
        u = json.loads(pathlib.Path(f).read_text(encoding="utf-8"))
        for k in tot:
            tot[k] += int(u.get(k, 0))
    except (OSError, ValueError):
        pass
if final_usage and files:
    pathlib.Path(final_usage).write_text(json.dumps({**tot, "source": "taskrail-rail-aggregate"}), encoding="utf-8")
