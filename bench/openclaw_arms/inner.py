"""Runs INSIDE the sandbox: private OpenClaw home, one chat turn, dump. Args: job.json (written by run.py). Writes /out/inner.json."""
import json, os, pathlib, socket, subprocess, sys, time, urllib.request

J = json.load(open(sys.argv[1]))
H, P, OUT = pathlib.Path("/home/user"), pathlib.Path("/home/user/proj"), pathlib.Path("/opt/out")
OC, res, T0 = "openclaw", {"steps": []}, time.time()


def sh(name, v, timeout=180, cwd=H):
    t = time.time()
    try:
        r = subprocess.run(v, cwd=cwd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        rc, out, err = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as e:
        rc, out, err = 124, (e.stdout or b"").decode("utf8", "replace"), "timeout"
    (OUT / (name + ".txt")).write_text(out + "\n--- stderr\n" + err)
    res["steps"].append([name, rc, round(time.time() - t, 1)])
    return rc, out


def main():
    port = str(J["port"])
    rc, _ = sh("onboard", [OC, "onboard", "--non-interactive", "--accept-risk", "--auth-choice", "custom-api-key", "--custom-api-key", "sandbox-no-key",
                           "--custom-base-url", J["base_url"], "--custom-compatibility", "openai-responses", "--custom-provider-id", "relay", "--custom-model-id", J["model"],
                           "--skip-daemon", "--skip-health", "--skip-channels", "--skip-skills", "--skip-search", "--skip-ui", "--skip-hooks"])
    if rc:
        return "onboard failed"
    f = H / ".openclaw/openclaw.json"
    c = json.loads(f.read_text())
    c["gateway"].update(port=J["port"], bind="loopback")
    c["agents"]["defaults"]["thinkingDefault"] = J["thinking"]
    ms = c["models"]["providers"]["relay"]["models"]   # the same two models are listed in every arm
    ms[:] = [dict(ms[0], id=i, name=i, reasoning=True, contextWindow=272000, maxTokens=16000) for i in J["models"]]
    f.write_text(json.dumps(c, indent=1))
    # A used assistant, not one on its first day: otherwise the prompt holds OpenClaw's first-run ritual ("name your assistant") and some models stop to ask
    ws = H / ".openclaw/workspace"
    (ws / "BOOTSTRAP.md").unlink(missing_ok=True)
    (ws / "IDENTITY.md").write_text("# IDENTITY.md - Who Am I?\n\n- **Name:** Claw\n- **Creature:** assistant\n- **Vibe:** calm\n- **Emoji:** none\n")
    if J["taskrail"]:
        rc, _ = sh("setup", ["taskrail", "setup-openclaw", "--project", str(P), "--check", J["check"], "--yes"] + (["--worker-model", "relay/" + J["worker_model"]] if J["worker_model"] else []))
        if rc:
            return "setup-openclaw failed"
    (OUT / "config.json").write_text(f.read_text())
    gw = subprocess.Popen([OC, "gateway", "run", "--port", port], cwd=H, stdin=subprocess.DEVNULL, stdout=open(OUT / "gateway.log", "ab"), stderr=subprocess.STDOUT)
    t = time.time()
    while True:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", J["port"])) == 0:
                break
        if gw.poll() is not None or time.time() - t > 120:
            return "gateway did not start"
        time.sleep(.3)
    res["setup_s"] = round(time.time() - T0, 1)
    if J["taskrail"]:
        sh("verify", ["taskrail", "setup-openclaw", "--project", str(P), "--verify"])
    res["turn_start"] = time.time()
    rc, out = sh("turn", [OC, "agent", "--agent", "main", "--session-id", J["session"], "--json", "--timeout", str(J["timeout"]), "-m", J["message"]], timeout=J["timeout"] + 60)
    res["turn_end"] = time.time()
    # subagents may still work after the chat command has returned: wait until no model call has run for a while (longer if native subagents exist)
    quiet = 25 if (OUT / "turn.txt").read_text().find('"childSessionKey"') >= 0 else 5
    while time.time() - res["turn_end"] < 900:
        q = json.load(urllib.request.urlopen(J["base_url"][:-3] + "/idle", timeout=10))
        if q["in_flight"] == 0 and (q["idle_s"] is None or q["idle_s"] >= quiet):
            break
        time.sleep(1)
    else:
        res["not_idle"] = True
    res["last_call_end"] = time.time() - (q["idle_s"] or 0)
    try:
        d = json.loads(out[out.index("{"):])
        m = d.get("result", d)
        res["final_text"] = "\n".join(x.get("text") or "" for x in m.get("payloads", []))
        res["chat_usage"] = m["meta"]["agentMeta"].get("usage")
    except Exception as e:  # noqa: BLE001
        res["final_text"] = None
        res["turn_error"] = type(e).__name__
    if J["taskrail"]:
        for n in ("status", "review", "stats", "budget"):
            sh("tr_" + n, ["taskrail", n], cwd=P)
    sh("dump", ["node", "/opt/bench/dump.mjs", str(H / ".openclaw/agents/main/agent/openclaw-agent.sqlite")])
    gw.terminate()
    try:
        gw.wait(15)
    except subprocess.TimeoutExpired:
        gw.kill()
    return None if rc == 0 else "turn exit code %s" % rc


try:
    res["infra_error"] = main()
except Exception as e:  # noqa: BLE001
    res["infra_error"] = "%s: %s" % (type(e).__name__, e)
(OUT / "inner.json").write_text(json.dumps(res, indent=1))
