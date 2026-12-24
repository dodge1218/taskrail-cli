"""FinOps whole-workflow benchmark: native OpenClaw vs TaskRail-controlled bounded workers, same model/provider/sandbox/workload.

Runs on the OpenClaw host. Standard library only. Usage:
  python3 bench.py run ARM RUN_ID          one run of arm A|B|C (writes runs/RUN_ID.json)
  python3 bench.py plan N_REPS SEED        randomized order of A,B,C x N_REPS with budget gates between runs

Evidence sources (provider-reported unless noted):
  * per inference call: Codex rollout `token_count` events (input_tokens incl. cached, cached_input_tokens,
    cache_write_input_tokens, output_tokens, reasoning_output_tokens) and rate_limits.primary.used_percent
  * per agent turn: `openclaw agent --json` meta (usage, OpenClaw cost estimate = API-equivalent, MODELED; durationMs)
  * verification: hidden/check.py, run on the host on a COPY of the workspace; workers cannot read or write it
"""
import calendar, glob, json, os, random, re, shutil, subprocess, sys, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # finops_bench/
BASE = os.environ.get("FB_BASE", os.path.expanduser("~/tr-fb"))
FIXTURE, HIDDEN, RUNS = os.path.join(ROOT, "fixture"), os.path.join(BASE, "hidden"), os.path.join(ROOT, "runs")
# Host paths come from the environment (portability correction after the benchmark; see PREREG.md). Defaults resolve to
# the same locations the benchmark used when run from the benchmark host account.
OC_ROOT = os.environ.get("FB_OC_ROOT", os.path.expanduser("~/tr-oc"))
STATE = OC_ROOT + "/state"
OCENV = {"HOME": OC_ROOT + "/home", "OPENCLAW_HOME": OC_ROOT + "/home", "OPENCLAW_STATE_DIR": STATE,
         "OPENCLAW_CONFIG_PATH": STATE + "/openclaw.json", "CODEX_HOME": OC_ROOT + "/home/.codex",
         "PATH": OC_ROOT + "/home/.openclaw/tools/cli-node/tools/node-v24.24.0/bin:/usr/local/bin:/usr/bin:/bin"}
OC = [OC_ROOT + "/node_modules/.bin/openclaw", "--profile", "taskrail"]
OPENSHELL = OC_ROOT + "/cfg/openshell-wrap.sh"
AGENT = {"A": "wlnative", "B": "wlopt", "C": "wlworker"}
USER_INSTRUCTION = ("Complete the work order in WORK_ORDER.md (the ledgerkit 0.4.0 maintenance release). "
                    "Work in the repository in your workspace and tell me when it is done.")
MAX_HUMAN_FOLLOWUPS = 2          # native arms: the human checks the result and reports failing checks, at most twice
WORKER_ATTEMPTS = 2              # TaskRail arm: first attempt + one targeted recovery
WORKER_BUDGET = 600_000          # processed tokens per worker (checked after each turn; a turn is not interrupted mid-way)
RUN_BUDGET = 2_500_000           # processed tokens per workflow run (all arms)
TURN_TIMEOUT = 1800


def now():
    return time.time()


def oc_turn(agent, sid, msg):
    t0 = now()
    p = subprocess.run(OC + ["agent", "--agent", agent, "--session-id", sid, "--json", "-m", msg], env=OCENV,
                       cwd=OC_ROOT, capture_output=True, text=True, timeout=TURN_TIMEOUT)
    rec = {"agent": agent, "session": sid, "t0": t0, "t1": now(), "message_chars": len(msg), "rc": p.returncode}
    try:
        d = json.loads(p.stdout)
        m = d["result"]["meta"]
        rec.update(status=d.get("status"), text=(d["result"]["payloads"] or [{}])[-1].get("text", "")[:2000],
                   usage=m["agentMeta"].get("usage"), duration_ms=m.get("durationMs"),
                   sys_chars=m.get("systemPromptReport", {}).get("systemPrompt", {}).get("chars"),
                   tool_schema_chars=m.get("systemPromptReport", {}).get("tools", {}).get("schemaChars"),
                   skills_chars=m.get("systemPromptReport", {}).get("skills", {}).get("promptChars"))
    except Exception as e:  # noqa: BLE001
        rec.update(status="error", error=f"{type(e).__name__}: {e}", stderr=p.stderr[-800:], stdout=p.stdout[-800:])
    return rec


def provider_calls(agent, t0, t1):
    """Per-call usage from Codex rollouts of this agent written in [t0, t1]. Deduped by cumulative total per rollout file."""
    out = []
    for f in glob.glob(f"{STATE}/agents/{agent}/agent/codex-home/sessions/**/*.jsonl", recursive=True):
        if os.path.getmtime(f) < t0 - 5:
            continue
        last_total = -1
        for line in open(f, encoding="utf-8"):
            try:
                x = json.loads(line)
            except ValueError:
                continue
            p = x.get("payload") or {}
            if p.get("type") != "token_count" or not p.get("info"):
                continue
            ts = calendar.timegm(time.strptime(x["timestamp"][:19], "%Y-%m-%dT%H:%M:%S"))
            tot = p["info"]["total_token_usage"]["total_tokens"]
            if tot == last_total:
                continue
            last_total = tot
            if not (t0 - 5 <= ts <= t1 + 5):
                continue
            u = p["info"]["last_token_usage"]
            out.append({"ts": ts, "rollout": os.path.basename(f), "agent": agent, "input_total": u.get("input_tokens"),
                        "cached": u.get("cached_input_tokens"), "cache_write": u.get("cache_write_input_tokens"),
                        "cache_write_field_present": "cache_write_input_tokens" in u, "output": u.get("output_tokens"),
                        "reasoning": u.get("reasoning_output_tokens"), "total": u.get("total_tokens"),
                        "used_percent": ((p.get("rate_limits") or {}).get("primary") or {}).get("used_percent")})
    return sorted(out, key=lambda c: c["ts"])


def processed(turns):
    return sum((t.get("usage") or {}).get("total", 0) for t in turns)


def reset_workspace(agent):
    ws = f"{BASE}/ws/{agent}"
    shutil.rmtree(ws, ignore_errors=True)
    shutil.copytree(FIXTURE, ws)
    return ws


def verify(ws, run_id, tasks=()):
    """Independent check on a snapshot copy; the worker cannot influence the checker or its expected values."""
    snap = f"{BASE}/verify/{run_id}-{int(now() * 1000)}"
    shutil.copytree(ws, snap, ignore=shutil.ignore_patterns(".openclaw*", "__pycache__"))
    t0 = now()
    p = subprocess.run(["python3", f"{HIDDEN}/check.py", snap, *tasks], capture_output=True, text=True, timeout=300)
    try:
        res = json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        res = {"CHECKER": {"pass": False, "reason": "checker output unreadable: " + p.stderr[-300:]}}
    return res, round(now() - t0, 2)


def sandboxes():
    p = subprocess.run([OPENSHELL, "sandbox", "list"], capture_output=True, text=True, env={"HOME": OCENV["HOME"], "PATH": OCENV["PATH"]})
    return {l.split()[0] for l in p.stdout.splitlines()[1:] if l.strip()}


def failing(res):
    return {k: v["reason"] for k, v in res.items() if not v["pass"]}


def run_native(arm, run_id, rec):
    agent = AGENT[arm]
    ws = reset_workspace(agent)
    sid = f"{run_id}"
    msg = USER_INSTRUCTION
    for attempt in range(1 + MAX_HUMAN_FOLLOWUPS):
        t = oc_turn(agent, sid, msg)
        t["role"] = "agent" if attempt == 0 else "agent-after-human-feedback"
        rec["turns"].append(t)
        res, vsec = verify(ws, run_id)
        rec["checks"].append({"after_turn": len(rec["turns"]), "result": res, "seconds": vsec})
        if not failing(res):
            break
        if processed(rec["turns"]) >= RUN_BUDGET:
            rec["budget_stop"] = True
            break
        if attempt < MAX_HUMAN_FOLLOWUPS:
            rec["human_interventions"] += 1
            msg = ("I checked your work and it is not complete. These acceptance checks fail:\n" +
                   "\n".join(f"- {k}: {v}" for k, v in failing(res).items()) + "\nPlease fix them.")
    rec["final"] = rec["checks"][-1]["result"]


def work_items():
    txt = open(os.path.join(FIXTURE, "WORK_ORDER.md"), encoding="utf-8").read()
    rules = txt.split("\n1. ", 1)[0].split("\n", 1)[1].strip()
    items = re.findall(r"^\d\. (\*\*.*?\((T\d)[^)]*\)\.\*\*.*?)(?=^\d\. |^Done means)", txt, flags=re.S | re.M)
    return rules, [(tid, body.strip()) for body, tid in items]


DEPS = {"T1": [], "T2": [], "T3": [], "T4": ["T1", "T3"], "T5": ["T1", "T2", "T3", "T4"]}


def run_taskrail(arm, run_id, rec):
    agent = AGENT[arm]
    ws = reset_workspace(agent)
    rules, items = work_items()
    item = dict(items)
    rec["plan"] = [{"task": t, "depends_on": DEPS[t], "chars": len(item[t])} for t in item]  # deterministic decomposition, 0 inference
    lock, receipts = threading.Lock(), {}

    def worker(tid):
        sid = f"{run_id}-{tid}"
        prior = "".join(f"\n- {d}: completed and independently verified." for d in DEPS[tid])
        msg = (f"You are one worker in a maintenance job on this repository (ledgerkit, Python 3 standard library only).\n"
               f"Rules: {rules}\nYour task {tid}:\n{item[tid]}\n" + (f"Already done by other workers:{prior}\n" if prior else "") +
               "Change only what your task needs. Before finishing run `python3 -m unittest discover -s tests`. "
               "Reply with one short line: done, or blocked and why.")
        used = 0
        for attempt in range(WORKER_ATTEMPTS):
            with lock:
                if processed(rec["turns"]) >= RUN_BUDGET:
                    rec["budget_stop"] = True
                    receipts[tid] = {"status": "stopped", "reason": "run budget exhausted before attempt", "attempts": attempt}
                    return
            t = oc_turn(agent, sid, msg)
            t["role"] = f"worker:{tid}:attempt{attempt + 1}"
            used += (t.get("usage") or {}).get("total", 0)
            with lock:
                rec["turns"].append(t)
            res, vsec = verify(ws, f"{run_id}-{tid}", [tid])
            with lock:
                rec["checks"].append({"task": tid, "attempt": attempt + 1, "result": res, "seconds": vsec})
            bad = failing(res)
            if not bad:
                receipts[tid] = {"status": "verified", "attempts": attempt + 1, "tokens": used, "worker_claim": t.get("text", "")[:200]}
                return
            if used >= WORKER_BUDGET:
                receipts[tid] = {"status": "stopped", "reason": f"worker budget {WORKER_BUDGET} reached", "attempts": attempt + 1, "failing": bad}
                return
            msg = ("The independent acceptance check for your task failed:\n" + "\n".join(f"- {k}: {v}" for k, v in bad.items()) +
                   "\nFix exactly this. Reply with one short line when done.")
        receipts[tid] = {"status": "failed", "attempts": WORKER_ATTEMPTS, "tokens": used, "failing": bad}

    waves = [["T1", "T2", "T3"], ["T4"], ["T5"]]
    for wave in waves:
        ready = [t for t in wave if all(receipts.get(d, {}).get("status") == "verified" for d in DEPS[t])]
        for t in set(wave) - set(ready):
            receipts[t] = {"status": "skipped", "reason": "dependency not verified"}
        th = [threading.Thread(target=worker, args=(t,)) for t in ready]
        [x.start() for x in th]
        [x.join() for x in th]
    res, vsec = verify(ws, f"{run_id}-final")
    rec["checks"].append({"task": "ALL", "result": res, "seconds": vsec})
    rec["final"] = res
    rec["receipts"] = receipts
    # compact result for the orchestrator/user, generated from receipts (no inference)
    rec["outcome_report"] = {"accomplished": [t for t, r in receipts.items() if r["status"] == "verified"],
                             "needs_human": {t: r for t, r in receipts.items() if r["status"] != "verified"},
                             "verified_complete": not failing(res)}


def run(arm, run_id):
    os.makedirs(RUNS, exist_ok=True)
    rec = {"run_id": run_id, "arm": arm, "agent": AGENT[arm], "model": "openai/gpt-6-luna", "thinking": "low",
           "t0": now(), "turns": [], "checks": [], "human_interventions": 0, "budget_stop": False}
    before = sandboxes()
    try:
        (run_native if arm in "AB" else run_taskrail)(arm, run_id, rec)
    except Exception as e:  # noqa: BLE001
        rec["error"] = f"{type(e).__name__}: {e}"
    rec["t1"] = now()
    rec["wall_s"] = round(rec["t1"] - rec["t0"], 1)
    rec["calls"] = provider_calls(AGENT[arm], rec["t0"], rec["t1"])
    rec["verified_complete"] = bool(rec.get("final")) and not failing(rec["final"])
    new = sandboxes() - before
    for sb in new:
        subprocess.run([OPENSHELL, "sandbox", "delete", sb], capture_output=True, env={"HOME": OCENV["HOME"], "PATH": OCENV["PATH"]})
    rec["sandboxes_deleted"] = sorted(new)
    json.dump(rec, open(os.path.join(RUNS, f"{run_id}.json"), "w"), indent=1)
    c = rec["calls"]
    print(json.dumps({"run": run_id, "arm": arm, "verified": rec["verified_complete"], "wall_s": rec["wall_s"],
                      "turns": len(rec["turns"]), "calls": len(c), "processed_turn_total": processed(rec["turns"]),
                      "provider_total": sum(x["total"] or 0 for x in c), "human": rec["human_interventions"],
                      "used_percent_last": c[-1]["used_percent"] if c else None, "fail": failing(rec.get("final") or {})}))
    return rec


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "plan":
        reps, seed = int(sys.argv[2]), int(sys.argv[3])
        cap_tokens, min_left = int(os.environ.get("FB_CAP", "4000000")), float(os.environ.get("FB_MIN_LEFT", "45"))
        order = [a for a in "ABC" for _ in range(reps)]
        random.Random(seed).shuffle(order)
        spent, n = 0, {}
        print("order", order, flush=True)
        for arm in order:
            n[arm] = n.get(arm, 0) + 1
            r = run(arm, f"{arm}{n[arm]}-s{seed}")
            spent += sum(x["total"] or 0 for x in r["calls"]) or processed(r["turns"])
            up = next((x["used_percent"] for x in reversed(r["calls"]) if x["used_percent"] is not None), None)
            print(json.dumps({"cumulative_processed": spent, "used_percent": up}), flush=True)
            if spent >= cap_tokens or (up is not None and 100 - up <= min_left):
                print("STOP: benchmark cap reached", flush=True)
                break
