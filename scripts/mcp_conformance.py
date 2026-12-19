"""Independent MCP client conformance probe for the TaskRail stdio server. Standard library only.

It speaks the protocol from the specification, not through any TaskRail code, so a pass shows that a client that is not
Claude Code or Codex can use the server. It checks what the server really promises (tool invocation over stdio) and
records, rather than hides, what it does not.

  python scripts/mcp_conformance.py [--server "cmd ..."] [--json out.json]

Exit 0 only if every REQUIRED check passes. Each check prints PASS/FAIL with evidence; limitations print as NOTE.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading


def split(cmd):
    parts = shlex.split(cmd, posix=os.name != "nt")
    return [x[1:-1] if len(x) > 1 and x[0] == x[-1] == '"' else x for x in parts]


class Client:
    def __init__(self, argv, cwd):
        self.p = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, encoding="utf-8", bufsize=1, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        self.n = 0
        self.err = []
        threading.Thread(target=lambda: [self.err.append(x) for x in self.p.stderr], daemon=True).start()

    def send(self, obj):
        self.p.stdin.write(json.dumps(obj) + "\n")
        self.p.stdin.flush()

    def request(self, method, params=None, timeout=60):
        self.n += 1
        msg = {"jsonrpc": "2.0", "id": self.n, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        while True:  # skip replies to earlier malformed probes (their ids differ); a real client matches by id
            box = []
            t = threading.Thread(target=lambda: box.append(self.p.stdout.readline()), daemon=True)
            t.start()
            t.join(timeout)
            if not box or not box[0]:
                raise TimeoutError(f"no response to {method}")
            reply = json.loads(box[0])
            if reply.get("id") == self.n:
                return reply

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(10)
        except Exception:
            self.p.kill()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default=f'"{sys.executable}" -m taskrail.mcp_server')
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    results, notes = [], []

    def check(name, ok, evidence=""):
        results.append({"check": name, "ok": bool(ok), "evidence": str(evidence)[:300]})
        print(("PASS " if ok else "FAIL ") + name + (f"  [{str(evidence)[:140]}]" if evidence else ""))

    with tempfile.TemporaryDirectory() as work:
        c = Client(split(a.server), work)
        try:
            r = c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "independent-probe", "version": "0"}})["result"]
            check("initialize returns serverInfo, capabilities.tools, protocolVersion", r.get("serverInfo", {}).get("name") == "taskrail" and "tools" in r.get("capabilities", {}) and r.get("protocolVersion"), r.get("protocolVersion"))
            c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            tools = c.request("tools/list")["result"]["tools"]
            names = {t["name"] for t in tools}
            check("tools/list: every tool has name, description and an object inputSchema", all(t.get("description") and t.get("inputSchema", {}).get("type") == "object" for t in tools), sorted(names))
            check("approval tools are NOT exposed (an agent cannot approve its own work)", not (names & {"taskrail_approve", "taskrail_reject", "taskrail_revise"}), "")
            ini = c.request("tools/call", {"name": "taskrail_init", "arguments": {}})["result"]
            check("tools/call taskrail_init bootstraps a fresh project (MCP-only clients need no terminal)", not ini.get("isError"), ini["content"][0]["text"][:80])
            new = c.request("tools/call", {"name": "taskrail_new", "arguments": {"goal": "probe: create a spec", "check_command": ["python -c pass", "-v-looks-like-a-flag"]}})["result"]
            check("tools/call taskrail_new succeeds in an empty directory", not new.get("isError") and new["content"][0]["type"] == "text", new["content"][0]["text"][:100])
            st = c.request("tools/call", {"name": "taskrail_status", "arguments": {}})["result"]
            check("tools/call taskrail_status reflects the task just created", not st.get("isError") and "no active task" not in st["content"][0]["text"].lower(), st["content"][0]["text"][:100])
            # compare with the terminal on the same directory: same implementation => same state text
            term = subprocess.run([sys.executable, "-m", "taskrail.cli", "status"], cwd=work, capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"}).stdout.strip()
            check("terminal `taskrail status` output is contained verbatim in the MCP result", term and term in st["content"][0]["text"], term[:80])
            bad = c.request("tools/call", {"name": "no_such_tool", "arguments": {}})
            check("unknown tool yields a JSON-RPC error, not a crash", "error" in bad and bad["error"]["code"] == -32602, bad.get("error"))
            bad2 = c.request("tools/call", {"name": "taskrail_new", "arguments": {"goal": 7}})
            check("invalid arguments yield a JSON-RPC error", "error" in bad2, bad2.get("error"))
            nm = c.request("no/such/method")
            check("unknown method yields -32601", nm.get("error", {}).get("code") == -32601, nm.get("error"))
            c.send({"jsonrpc": "2.0", "id": 999})
            c.send("not json at all")
            pg = c.request("ping")
            check("server survives malformed input and still answers ping", "result" in pg, "")
        finally:
            c.close()
    # version negotiation (MCP lifecycle): a supported requested version is echoed; an unknown one gets the server's newest, not an error
    for asked, want in (("2024-11-05", "2024-11-05"), ("2025-03-26", "2025-03-26"), ("2025-06-18", "2025-06-18")):
        r2 = Client(split(a.server), tempfile.gettempdir())
        try:
            got = r2.request("initialize", {"protocolVersion": asked, "capabilities": {}, "clientInfo": {"name": "x", "version": "0"}})["result"]["protocolVersion"]
            check(f"negotiation: a client asking for {asked} is answered with {asked}", got == want, got)
        finally:
            r2.close()
    r2 = Client(split(a.server), tempfile.gettempdir())
    try:
        got = r2.request("initialize", {"protocolVersion": "1999-01-01", "capabilities": {}, "clientInfo": {"name": "x", "version": "0"}})["result"]["protocolVersion"]
        check("negotiation: an unknown version is answered with a version the server supports", got in ("2025-06-18", "2025-03-26", "2024-11-05"), got)
        e = r2.request("initialize", {"capabilities": {}})
        check("initialize without protocolVersion (out of spec) still answers with a supported version", e.get("result", {}).get("protocolVersion") == "2025-06-18", e.get("error") or e.get("result", {}).get("protocolVersion"))
    finally:
        r2.close()
    notes.append("tool invocation only: no resources, prompts, sampling or notifications are offered; the server cannot observe or steer the calling agent")
    for n in notes:
        print("NOTE " + n)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"results": results, "notes": notes}, f, indent=1)
    return 0 if all(x["ok"] for x in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
