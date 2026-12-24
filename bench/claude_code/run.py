"""Claude Code with and without TaskRail, on the tasks and hidden checks of openclaw_arms. Linux, bubblewrap; one fresh home and project per run.
python3 run.py ROOT BATCH ARMS TASKS REPS PARALLEL     ROOT has tr/venv (TaskRail installed; no copy of this repository inside tr), claude (program), relay_token
CN: sonnet alone. CT: sonnet, TaskRail, approved haiku worker. CH: haiku alone (is a saving only the cheaper model?).
TR: no chat; taskrail-router with haiku, the visible check, and one more try with sonnet if the check fails."""
import concurrent.futures as cf, json, os, pathlib, random, shlex, subprocess, sys, threading, time
root, batch, arms, names, reps, par = pathlib.Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3].split(","), sys.argv[4].split(","), int(sys.argv[5]), int(sys.argv[6])
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "openclaw_arms"))
import tasks
TOK, OUT, L = (root / "relay_token").read_text().strip(), root / "out" / batch, threading.Lock()
TOOLS = "Read,Write,Edit,Bash,Glob,Grep"
CC = "/opt/claude/claude"
WORKER = ("taskrail-usage-wrap --format claude -- %s -p --model claude-haiku-5-5 --output-format stream-json --verbose --strict-mcp-config --tools %s --allowedTools %s -- "
          "\"Read BRIEF.md in this folder and do exactly what it says. You are the worker: do the work yourself.\"" % (CC, TOOLS, TOOLS))


def one(arm, name, rep):
    run = "%s_%s_%s_r%d" % (batch, arm, name, rep)
    d = OUT / run
    if d.exists():
        return
    home = d / "home"
    tasks.build(name, home)
    (d / "o").mkdir()
    env = {"HOME": "/home/user", "USER": "user", "PATH": ("/opt/tr/venv/bin:" if arm == "CT" else "") + "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "ANTHROPIC_API_KEY": TOK,
           "ANTHROPIC_BASE_URL": os.environ.get("BENCH_RELAY", "http://127.0.0.1:18559") + "/" + run, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1",
           "ANTHROPIC_DEFAULT_HAIKU_MODEL": "claude-haiku-5-5", "MCP_TOOL_TIMEOUT": "960000"}
    v = ["nice", "bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/home", "--tmpfs", "/opt", "--ro-bind", str(root / "claude"), "/opt/claude",
         "--ro-bind", str(root / "tr"), "/opt/tr", "--bind", str(home), "/home/user", "--bind", str(d / "o"), "/opt/out", "--unshare-pid", "--die-with-parent", "--clearenv", "--chdir", "/home/user/proj"]
    for k, x in env.items():
        v += ["--setenv", k, x]
    model = "claude-haiku-5-5" if arm == "CH" else "claude-sonnet-5-6"
    msg, allow, more = tasks.prompt(name), TOOLS, "--strict-mcp-config"
    script = "set -e\n"
    if arm == "CT":
        (home / "mcp.json").write_text(json.dumps({"mcpServers": {"taskrail": {"command": "/opt/tr/venv/bin/taskrail-mcp", "args": []}}}))
        script += "mkdir -p .claude/skills; cp -r /opt/tr/src/skills/taskrail .claude/skills/taskrail\ntaskrail authorize --yes --check %s --command %s > /opt/out/authorize.txt\n" % (shlex.quote(tasks.CHECK_CMD), shlex.quote(WORKER))
        msg, allow, more = "/taskrail " + msg, "mcp__taskrail," + TOOLS, "--mcp-config /home/user/mcp.json --strict-mcp-config"
    if arm == "TR":
        price = {"claude-haiku-5-5": {"in": .1, "cached": .01, "cache_write": .125, "out": .5}, "claude-sonnet-5-6": {"in": 2, "cached": .1, "cache_write": 2.5, "out": 10}}
        (home / "key.env").write_text("ANTHROPIC_API_KEY=%s\n" % TOK)
        (home / "router.json").write_text(json.dumps({"tiers": {"cheap": "claude-haiku-5-5", "mid": "claude-sonnet-5-6"}, "default_account": "a", "usd_per_1m": price, "max_output_tokens_per_call": 8000,
            "accounts": {"a": {"provider": "anthropic", "env_file": "/home/user/key.env", "key_var": "ANTHROPIC_API_KEY", "base_url": env["ANTHROPIC_BASE_URL"], "limit": "usd", "credit_usd": 2.0, "reserve_usd": 0.0,
                               "tiers": {"cheap": "claude-haiku-5-5", "mid": "claude-sonnet-5-6"}, "spend_log": "/home/user/spend.jsonl"}}, "spend_log": "/home/user/spend.jsonl"}))
        (home / "task.md").write_text(msg)
        script += ("exec /opt/tr/venv/bin/taskrail-router --task /home/user/task.md --root /home/user/proj --config /home/user/router.json --account a --tier cheap --effort medium --max-turns 40 "
                   "--accept-cmd %s --escalate-tier mid\n" % shlex.quote(tasks.CHECK_CMD))
    else:
        script += "exec %s -p --model %s --output-format stream-json --verbose %s --tools %s --allowedTools %s -- %s\n" % (CC, model, more, TOOLS, allow, shlex.quote(msg))
    t, err = time.time(), None
    try:
        with open(d / "o/chat.jsonl", "wb") as f, open(d / "o/err.txt", "wb") as g:
            rc = subprocess.run(v + ["/bin/bash", "-c", script], stdout=f, stderr=g, stdin=subprocess.DEVNULL, timeout=1500).returncode
        err = None if rc == 0 else "exit %d" % rc
    except subprocess.TimeoutExpired:
        err = "time limit"
    row = dict(run=run, arm=arm, task=name, rep=rep, wall_s=round(time.time() - t, 1), infra_error=err, load=os.getloadavg()[0])
    ev = [json.loads(l) for l in (d / "o/chat.jsonl").read_text(errors="replace").splitlines() if l.startswith("{")]
    row["final_text"] = next((e.get("result") for e in reversed(ev) if e.get("type") == "result"), None)
    row["taskrail_calls"] = sum(c.get("type") == "tool_use" and c["name"].startswith("mcp__taskrail") for e in ev if e.get("type") == "assistant" for c in e["message"]["content"])
    row["visible_pass"], _ = tasks.visible(name, home)
    row["hidden_pass"], row["quality"], row["hidden_detail"] = tasks.hidden(name, home / "proj")
    with L, (OUT / "rows.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
    print(time.strftime("%H:%M:%S"), run, "visible", row["visible_pass"], "hidden", row["hidden_pass"], row["wall_s"], "s", err or "", row["taskrail_calls"], flush=True)


OUT.mkdir(parents=True, exist_ok=True)
rnd, plan = random.Random(4), []
for r in range(1, reps + 1):
    bl = [[(a, n, r) for a in arms] for n in names]
    rnd.shuffle(bl)
    for b in bl:
        rnd.shuffle(b)
        plan += b
with cf.ThreadPoolExecutor(par) as ex:
    list(ex.map(lambda x: one(*x), plan))
