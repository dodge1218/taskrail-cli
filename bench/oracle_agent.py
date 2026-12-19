"""SYNTHETIC agent for harness self-tests only. It copies the task's reference solution into the work dir and writes
FABRICATED usage numbers. It measures nothing about any real agent. Never include its output in a result."""
import json, os, pathlib, shutil

task_dir = pathlib.Path(os.environ["BENCH_TASK_DIR"])
shutil.copytree(task_dir / "solution", pathlib.Path.cwd(), dirs_exist_ok=True)
n = int(os.environ.get("BENCH_ORACLE_TOKENS", "1000"))
usage = {"input": n, "cached": n * 3, "output": n // 10, "source": "oracle-synthetic"}
if os.environ.get("TASKRAIL_USAGE_FILE"):
    pathlib.Path(os.environ["TASKRAIL_USAGE_FILE"]).write_text(json.dumps(usage), encoding="utf-8")
print("oracle: applied reference solution (synthetic)")
