"""Install smoke test for the OpenClaw integration (no model, no network, no OpenClaw needed).

Usage:  python smoke_test.py /path/to/venv/bin/taskrail-mcp   (Windows: ...\\Scripts\\taskrail-mcp.exe)

Speaks MCP to taskrail-mcp exactly as OpenClaw's MCP client does (stdio JSON-RPC) in a fresh temporary project:
initialize -> tools/list -> init -> new (goal, acceptance check, budget) -> context -> run (shell worker) -> proof ->
status. Passes only if TaskRail's own acceptance check passes and the approval tool is absent. Its temporary folder is removed, also when it fails.
"""
import json, os, shutil, subprocess, sys, tempfile, threading, time


def remove(path):
    for _ in range(50):  # Windows refuses to delete the working folder of a program that is still ending
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return
        time.sleep(0.1)


def smoke(exe, base):
    proj, auth = os.path.join(base, "project"), os.path.join(base, "auth")
    os.mkdir(proj)
    check = " ".join(f'"{c}"' if " " in c else c for c in
                     [sys.executable, "-c", "import pathlib,sys; sys.exit(0 if pathlib.Path('hello.txt').read_text().strip()=='hi' else 1)"])
    worker = f'"{sys.executable}" -c "open(\'hello.txt\',\'w\').write(\'hi\\n\')"'
    env = {**os.environ, "TASKRAIL_AUTH_DIR": auth}
    cli = os.path.join(os.path.dirname(exe), "taskrail" + os.path.splitext(exe)[1])
    subprocess.run([cli, "authorize", "--yes", "--command=" + worker, "--check=" + check], cwd=proj, env=env, check=True)  # the person's part
    p = subprocess.Popen([exe], cwd=proj, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    timer = threading.Timer(90, p.kill)  # a server that hangs ends the test instead of blocking it
    timer.start()
    try:
        steps(p, check, worker)
    finally:
        timer.cancel()
        try:
            p.stdin.close()
            p.wait(timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()
            p.wait()


def steps(p, check, worker):
    n = 0

    def call(method, params=None):
        nonlocal n
        n += 1
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params or {}}) + "\n")
        p.stdin.flush()
        line = p.stdout.readline()
        if not line:
            raise SystemExit(f"FAIL {method}: the server ended")
        msg = json.loads(line)
        if "error" in msg:
            raise SystemExit(f"FAIL {method}: {msg['error']}")
        return msg["result"]

    def tool(name, args=None):
        r = call("tools/call", {"name": name, "arguments": args or {}})
        text = r["content"][0]["text"]
        print(f"--- {name}: {'error' if r['isError'] else 'ok'}\n{text[:600]}")
        return r, text

    init = call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}})
    names = {t["name"] for t in call("tools/list")["tools"]}
    print("server:", init["serverInfo"], "tools:", sorted(names))
    assert not {"taskrail_approve", "approve"} & names, "approval must not be exposed"
    assert not tool("taskrail_init")[0]["isError"], "init failed"
    r, text = tool("taskrail_new", {"goal": "write hi to hello.txt", "check_command": [check],
                                    "max_tokens": 5000, "max_minutes": 1})
    assert not r["isError"], "new failed"
    assert not tool("taskrail_context", {"repo": "."})[0]["isError"], "context failed"
    r, text = tool("taskrail_run", {"dry": False, "adapter": "shell", "command": worker + " "})
    assert r["isError"] and "Not authorized" in text, "a command nobody approved was started"
    r, _ = tool("taskrail_run", {"dry": False, "adapter": "shell", "command": worker})
    assert not r["isError"], "run failed"
    r, text = tool("taskrail_proof", {"check_acceptance": True})
    assert not r["isError"] and "Verification: verified" in text, "proof failed (acceptance check did not pass)"
    assert not tool("taskrail_status")[0]["isError"], "status failed"


if __name__ == "__main__":
    base = tempfile.mkdtemp(prefix="taskrail-smoke-")
    try:
        smoke(os.path.abspath(sys.argv[1]), base)
    finally:
        remove(base)
        if os.path.exists(base):
            print("could not remove", base, file=sys.stderr)
    print("SMOKE OK")
