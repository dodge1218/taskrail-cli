"""Recording pass-through between OpenClaw and the model endpoint; one process serves all runs.

python3 tap.py PORT OUTDIR UPSTREAM TOKENFILE    (UPSTREAM e.g. http://127.0.0.1:18557; "fake" = scripted answers, no model)
Request path /<run>/v1/responses. Appends one line per model call to OUTDIR/calls.jsonl and keeps the request body in
OUTDIR/bodies/<run>/NNN.json.gz (private, never commit). The sandbox holds no real token: the tap adds it."""
import gzip, hashlib, http.client, http.server, json, pathlib, re, sys, threading, time, urllib.parse

PORT, OUT, UP, TOKF = int(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else None
TOK = pathlib.Path(TOKF).read_text().strip() if TOKF else ""
LOCK, SEQ, BUSY = threading.Lock(), {}, {}   # BUSY: run -> [calls in flight, time of last end]
CALLS = OUT / "calls.jsonl"


def text_of(item):
    c = item.get("content")
    return c if isinstance(c, str) else " ".join(x.get("text", "") for x in c or [] if isinstance(x, dict))


def describe(d):
    items = d.get("input") if isinstance(d.get("input"), list) else [{"role": "user", "content": d.get("input") or ""}]
    size, users = {}, []
    for q in items:
        n = q.get("type") or "message"
        n += ":" + q["role"] if "role" in q else ""
        size[n] = size.get(n, 0) + len(json.dumps(q))
        if q.get("role") == "user":
            users.append(text_of(q))
    tools = d.get("tools") or []
    dev = [q for q in items if q.get("role") in ("system", "developer")]
    pre = json.dumps([d.get("instructions"), tools, dev[:1]])
    return dict(model=d.get("model"), effort=(d.get("reasoning") or {}).get("effort"), cache_key=d.get("prompt_cache_key"),
                instr=len(d.get("instructions") or ""), tools_chars=len(json.dumps(tools)), tools=[t.get("name") or t.get("type") for t in tools],
                items=size, prefix=hashlib.sha256(pre.encode()).hexdigest()[:10], session=(re.findall(r"\bsession=(\S+)", " ".join(users) + " ".join(text_of(q) for q in dev)) or [None])[-1], n_users=len(users))


def usage_of(txt):
    us = None
    for l in [z[5:] for z in txt.splitlines() if z.startswith("data:")] or [txt]:
        try:
            q = json.loads(l)
        except ValueError:
            continue
        u = (q.get("response") or q).get("usage") if isinstance(q, dict) else None
        us = u or us
    if not us:
        return None   # unknown, never zero
    det = us.get("input_tokens_details") or {}
    ca, w = det.get("cached_tokens") or 0, det.get("cache_write_tokens") or 0
    return dict(fresh=us.get("input_tokens", 0) - ca - w, cached=ca, cache_write=w, output=us.get("output_tokens", 0),
                reasoning=(us.get("output_tokens_details") or {}).get("reasoning_tokens"))


def fake_answer(d):
    """A scripted 'model': plays the native agent, the TaskRail chat agent and the worker; needs /opt/solution in the sandbox."""
    items = d["input"]
    last = max(i for i, q in enumerate(items) if q.get("role") == "user")
    step = sum(q.get("type") == "function_call_output" for q in items[last:])
    msg = text_of(items[last])
    chk = (re.search(r"`(python3 /home/user/checks/[^`]+)`", msg) or [None, "false"])[1]
    ex = lambda c: ("exec", {"command": c})
    if "FAKEWORKER" in msg:
        plan = [ex("cp -r /opt/solution/. /home/user/proj/")]
    elif "/taskrail" in msg and "taskrail__taskrail_do" in json.dumps(items[:2]):
        plan = [("dispatch_action", {"id": "taskrail__taskrail_do", "args": {"goal": "FAKEWORKER do the work", "check_command": [chk]}})]
    elif "/taskrail" in msg:
        plan = [("dispatch_action", {"id": "taskrail__taskrail_" + n, "args": x}) for n, x in (("init", {}), ("new", {"goal": "fake", "check_command": [chk]}), ("proof", {}),
                ("run", {"dry": False, "adapter": "shell", "instructions": "FAKEWORKER do the work"}), ("proof", {}))]
    else:
        plan = [ex("cd /home/user/proj && %s; cp -r /opt/solution/. /home/user/proj/" % chk), ex("cd /home/user/proj && " + chk)]
    if step < len(plan):
        n, a = plan[step]
        out = {"type": "function_call", "id": "fc_%d" % step, "call_id": "call_%d_%d" % (last, step), "name": n, "arguments": json.dumps(a), "status": "completed"}
    else:
        out = {"type": "message", "id": "m1", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "passed: the check passes.", "annotations": []}]}
    u = {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 600, "cache_write_tokens": 100}, "output_tokens": 50, "output_tokens_details": {"reasoning_tokens": 10}, "total_tokens": 1050}
    r = {"id": "r1", "object": "response", "created_at": int(time.time()), "model": d["model"], "status": "in_progress", "output": []}
    ev = [{"type": "response.created", "response": r}, {"type": "response.output_item.added", "output_index": 0, "item": {**out, **({"arguments": ""} if "arguments" in out else {"content": []})}}]
    if "arguments" in out:
        ev += [{"type": "response.function_call_arguments.delta", "item_id": out["id"], "output_index": 0, "delta": out["arguments"]},
               {"type": "response.function_call_arguments.done", "item_id": out["id"], "output_index": 0, "arguments": out["arguments"]}]
    else:
        p, t = {"item_id": "m1", "output_index": 0, "content_index": 0}, out["content"][0]
        ev += [{"type": "response.content_part.added", **p, "part": {**t, "text": ""}}, {"type": "response.output_text.delta", **p, "delta": t["text"]},
               {"type": "response.output_text.done", **p, "text": t["text"]}, {"type": "response.content_part.done", **p, "part": t}]
    ev += [{"type": "response.output_item.done", "output_index": 0, "item": out}, {"type": "response.completed", "response": {**r, "status": "completed", "output": [out], "usage": u}}]
    return "".join("event: %s\ndata: %s\n\n" % (e["type"], json.dumps({**e, "sequence_number": i})) for i, e in enumerate(ev)).encode()


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):   # /<run>/idle -> calls in flight, seconds since the last call ended
        n, t = BUSY.get(self.path.strip("/").split("/")[0], (0, 0))
        b = json.dumps({"in_flight": n, "idle_s": time.time() - t if t else None}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(b)

    def do_POST(self):
        m = re.fullmatch(r"/(\w+)/v1/responses(\?.*)?", self.path)
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        if not m:
            self.send_error(404)
            return
        run, d, t0 = m.group(1), json.loads(body), time.time()
        with LOCK:
            n = SEQ[run] = SEQ.get(run, 0) + 1
            BUSY[run] = [BUSY.get(run, [0])[0] + 1, time.time()]
        (OUT / "bodies" / run).mkdir(parents=True, exist_ok=True)
        (OUT / "bodies" / run / ("%03d.json.gz" % n)).write_bytes(gzip.compress(body))
        buf, status, err = b"", 0, None
        try:
            if UP == "fake":
                status, buf = 200, fake_answer(d)
                self.send_response(200); self.send_header("content-type", "text/event-stream"); self.end_headers()
                self.wfile.write(buf)
            else:
                u = urllib.parse.urlparse(UP)
                c = http.client.HTTPConnection(u.hostname, u.port, timeout=400)
                c.request("POST", "/s4b_%s/v1/responses" % run, body, {"content-type": "application/json", "accept": self.headers.get("accept", "*/*"), "authorization": "Bearer " + TOK})
                r = c.getresponse(); status = r.status
                self.send_response(status); self.send_header("content-type", r.getheader("content-type", "application/json")); self.end_headers()
                while True:
                    x = r.read1(65536)
                    if not x:
                        break
                    buf += x
                    try:
                        self.wfile.write(x); self.wfile.flush()
                    except OSError:
                        pass   # keep reading: the usage comes last
        except Exception as e:  # noqa: BLE001
            err = type(e).__name__
            if not status:
                self.send_error(502, err)
        finally:
            txt = buf.decode("utf8", "replace")
            row = dict(run=run, n=n, t=round(t0, 2), s=round(time.time() - t0, 2), status=status, usage=usage_of(txt), err=err or (txt[:300] if status >= 400 else None), **describe(d))
            with LOCK, CALLS.open("a") as f:
                f.write(json.dumps(row) + "\n")
                BUSY[run] = [BUSY[run][0] - 1, time.time()]


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
