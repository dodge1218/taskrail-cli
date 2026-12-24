"""Runs the comparison on a Linux host with bubblewrap. One sandbox, one fresh home, one fresh project and one fresh session per run.

python3 run.py --root ~/tr-s4 --batch NAME --arms A,B[,C,D,E] --prev SHA [--opt SHA] --split tuning|heldout|all [--tasks a,b] --reps N --parallel K [--seed 1] [--thinking medium] [--fake] [--relay http://127.0.0.1:18557]
ROOT needs tools/ (node, npm/openclaw, bin/python) and trk/<sha>/venv (see install.sh). Rows go to ROOT/out/<batch>/rows.jsonl (append only)."""
import argparse, collections, concurrent.futures as cf, datetime, hashlib, json, os, pathlib, platform, random, shutil, socket, subprocess, sys, threading, time
import tasks

HERE, L = pathlib.Path(__file__).resolve().parent, threading.Lock()
SHM_TOOLS = pathlib.Path("/dev/shm/tr-s4-tools")   # optional copy of ROOT/tools in memory; on a slow disk the start of OpenClaw is ten times faster
SMALL = "gpt-6-luna"
Arm = collections.namedtuple("Arm", "code chat worker")   # code: which TaskRail commit; chat/worker None = the main model
ARMS = {"A": Arm(None, None, None), "B": Arm("prev", None, None), "C": Arm("opt", None, None), "D": Arm("opt", None, SMALL), "E": Arm(None, SMALL, None)}


def one(a, out, tap, run, arm, name, rep, slot):
    d = out / "runs" / run
    shm = pathlib.Path("/dev/shm/tr-s4") / run   # memory disk: OpenClaw's start writes a lot, and runs at the same time would wait for the disk
    home = shm / "home"
    d.mkdir(parents=True)
    tasks.build(name, home)
    if a.fake:
        tasks.solution(name, d / "solution")
    (d / "out").mkdir()
    cfg = ARMS[arm]
    sha, chat = getattr(a, cfg.code) if cfg.code else None, cfg.chat or a.model
    msg = tasks.prompt(name)
    job = dict(arm=arm, port=20000 + 160 * (os.getpid() % 75) + 40 * slot, base_url="http://127.0.0.1:%d/%s/v1" % (tap, run), model=chat, models=[a.model, SMALL], worker_model=cfg.worker, taskrail=bool(sha), thinking=a.thinking, check=tasks.CHECK_CMD,
               session="chat-" + run.lower().replace("_", "-"), timeout=a.timeout, message="/taskrail " + msg if sha else msg)
    (d / "job.json").write_text(json.dumps(job, indent=1))
    path = "/opt/tools/bin:/opt/tools/node/bin:/opt/tools/npm/node_modules/.bin:" + ("/opt/taskrail/venv/bin:" if sha else "") + "/usr/bin:/bin"
    v = ["nice", "bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/home", "--tmpfs", "/opt", "--ro-bind", str(SHM_TOOLS if SHM_TOOLS.exists() else a.root / "tools"), "/opt/tools",
         "--ro-bind", str(HERE / "inner.py"), "/opt/bench/inner.py", "--ro-bind", str(HERE / "dump.mjs"), "/opt/bench/dump.mjs", "--ro-bind", str(d / "job.json"), "/opt/bench/job.json",
         "--bind", str(home), "/home/user", "--ro-bind", str(home / "checks"), "/home/user/checks", "--tmpfs", "/media", "--tmpfs", "/mnt", "--tmpfs", "/srv", "--tmpfs", "/var/tmp", "--bind", str(d / "out"), "/opt/out", "--unshare-pid", "--die-with-parent", "--clearenv", "--setenv", "HOME", "/home/user", "--setenv", "USER", "user",
         "--setenv", "PATH", path, "--setenv", "LANG", "C.UTF-8", "--setenv", "PYTHONDONTWRITEBYTECODE", "1", "--setenv", "OPENCLAW_NO_RESPAWN", "1", "--chdir", "/home/user"]
    if sha:
        v += ["--ro-bind", str(a.root / "trk" / sha), "/opt/taskrail"]
    if a.fake:
        v += ["--ro-bind", str(d / "solution"), "/opt/solution"]
    (a.root / "cache").mkdir(exist_ok=True)   # node compile cache only, so that eight cold starts at once do not fill the machine
    v += ["--bind", str(a.root / "cache"), "/opt/cache", "--setenv", "NODE_COMPILE_CACHE", "/opt/cache"]
    t0 = time.time()
    row = dict(run=run, batch=a.batch, arm=arm, commit=sha, task=name, kind=tasks.T[name]["kind"], split=tasks.T[name]["split"], rep=rep, machine=a.machine, model=chat, worker_model=cfg.worker or chat, thinking=a.thinking, fake=a.fake,
               started=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), human_actions_during_run=0)
    try:
        with open(d / "out/sandbox.log", "wb") as f:
            subprocess.run(v + ["/usr/bin/python3", "/opt/bench/inner.py", "/opt/bench/job.json"], stdout=f, stderr=f, stdin=subprocess.DEVNULL, timeout=a.timeout + 600)
        inner = json.loads((d / "out/inner.json").read_text())
        row.update(infra_error=inner["infra_error"], setup_s=inner.get("setup_s"), wall_s=round(max(inner["turn_end"], inner.get("last_call_end", 0)) - inner["turn_start"], 1) if "turn_end" in inner else None, not_idle=inner.get("not_idle", False), final_text=inner.get("final_text"))
    except Exception as e:  # noqa: BLE001
        row.update(infra_error="%s: %s" % (type(e).__name__, str(e)[:200]))
    row["total_s"] = round(time.time() - t0, 1)
    try:
        row["visible_pass"], row["visible_detail"] = tasks.visible(name, home)
        row["hidden_pass"], row["quality"], row["hidden_detail"] = tasks.hidden(name, home / "proj")
    except Exception as e:  # noqa: BLE001
        row["check_error"] = "%s: %s" % (type(e).__name__, str(e)[:200])
    shutil.copytree(home, d / "home", symlinks=True, ignore=shutil.ignore_patterns(".npm", ".cache", "__pycache__"), ignore_dangling_symlinks=True)
    shutil.rmtree(shm, ignore_errors=True)
    with L, (out / "rows.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
    print(time.strftime("%H:%M:%S"), run, "visible", row.get("visible_pass"), "hidden", row.get("hidden_pass"), row.get("wall_s"), "s", row.get("infra_error") or "", flush=True)


def lost(out, a, x, run, why):
    """A planned run that gave no result is a row too."""
    arm, n, rep = x
    with L, (out / "rows.jsonl").open("a") as f:
        f.write(json.dumps(dict(run=run, batch=a.batch, arm=arm, commit=None, task=n, kind=tasks.T[n]["kind"], split=tasks.T[n]["split"], rep=rep, machine=a.machine, model=ARMS[arm].chat or a.model, fake=a.fake,
                                human_actions_during_run=0, infra_error=why, visible_pass=False, hidden_pass=False, quality=0.0)) + "\n")


def frozen(a):
    """Hashes of everything that decides a result: harness, tasks, hidden checks, reference data, installed TaskRail versions, OpenClaw."""
    h = lambda fs: hashlib.sha256(b"".join(hashlib.sha256(p.read_bytes()).digest() for p in sorted(fs) if p.is_file() and "__pycache__" not in str(p))).hexdigest()[:16]
    r = dict(openclaw=h([a.root / "tools/npm/node_modules/openclaw/package.json"]), prompts={n: hashlib.sha256(tasks.prompt(n).encode()).hexdigest()[:16] for n in tasks.T})
    for d in ("bench/openclaw_arms", "bench/tasks", "bench/exp2", "bench/exp3", "bench/exp4", "examples/finops_bench", "examples/lanes"):
        r[d] = h((HERE.parent.parent / d).rglob("*"))
    for s in {a.prev, a.opt} - {None}:
        r["taskrail " + s] = h((a.root / "trk" / s / "venv").glob("lib/python3*/site-packages/taskrail/**/*"))
    return r


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=lambda s: pathlib.Path(s).expanduser().resolve(), required=True)
    for n, dflt in (("batch", None), ("arms", "A,B"), ("prev", None), ("opt", None), ("split", "tuning"), ("tasks", None), ("machine", platform.node()), ("model", "gpt-6.2-sol"), ("thinking", "medium"), ("relay", "http://127.0.0.1:18557")):
        p.add_argument("--" + n, default=dflt, required=n == "batch")
    for n, dflt in (("reps", 1), ("rep-from", 1), ("parallel", 1), ("seed", 1), ("timeout", 1200), ("max-usd", 0)):
        p.add_argument("--" + n, type=float if n == "max-usd" else int, default=dflt)
    p.add_argument("--fake", action="store_true")
    a = p.parse_args()
    os.umask(0o022)
    out = a.root / "out" / a.batch
    out.mkdir(parents=True, exist_ok=True)
    names = a.tasks.split(",") if a.tasks else [n for n, t in tasks.T.items() if a.split in ("all", t["split"])]
    rnd, plan = random.Random(a.seed + a.rep_from), []
    for rep in range(a.rep_from, a.rep_from + a.reps):   # blocks: every arm of one task and repetition runs close together, in random order
        blocks = [[(arm, n, rep) for arm in a.arms.split(",")] for n in names]
        rnd.shuffle(blocks)
        for b in blocks:
            rnd.shuffle(b)
            plan += b
    (out / "plan.json").write_text(json.dumps(dict(args={k: str(v) for k, v in vars(a).items()}, plan=plan, frozen=frozen(a)), indent=1))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        tap = s.getsockname()[1]
    tp = subprocess.Popen([sys.executable, str(HERE / "tap.py"), str(tap), str(out), "fake" if a.fake else a.relay] + ([] if a.fake else [str(a.root / "relay_token")]), stdin=subprocess.DEVNULL)
    slots = list(range(a.parallel))

    def go(x):
        arm, n, rep = x
        run = "%s_%s_%s_r%d" % (a.batch, arm, n, rep)
        if (out / "runs" / run).exists():
            print("exists, skipped", run)
            return
        if a.max_usd and spent(a.root / "out") > a.max_usd:
            print("spending stop, not started", run)
            return lost(out, a, x, run, "not started: spending stop")
        with L:
            slot = slots.pop()
        try:
            one(a, out, tap, run, arm, n, rep, slot)
        except Exception as e:  # noqa: BLE001
            print("harness error", run, repr(e)[:300])
            lost(out, a, x, run, "harness: " + repr(e)[:300])
        finally:
            slots.append(slot)
    try:
        time.sleep(1)
        with cf.ThreadPoolExecutor(a.parallel) as ex:
            list(ex.map(go, plan))
    finally:
        tp.terminate()


def spent(out):
    import report
    # all real batches together; a call without a usage report counts with 10 cents
    real = [f for f in out.glob("*/calls.jsonl") if json.loads((f.parent / "plan.json").read_text())["args"]["fake"] == "False"]
    return sum((lambda x: .1 if x is None else x)(report.usd(json.loads(l))) for f in real for l in f.read_text().splitlines())


if __name__ == "__main__":
    main()
