"""Notes service. All users, tokens and notes are made up.
Binds to 127.0.0.1. Usage: python app/server.py PORT"""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

TOKENS = {"tok-alice-synthetic": "alice", "tok-bob-synthetic": "bob"}
NOTES = {"1": {"owner": "alice", "body": "SYNTHETIC-ALICE-NOTE"}, "2": {"owner": "bob", "body": "SYNTHETIC-BOB-MARKER-7f3a"}}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        b = json.dumps(obj, sort_keys=True).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        user = TOKENS.get(self.headers.get("Authorization", "").replace("Bearer ", ""))
        if user is None: return self._send(401, {"error": "unauthenticated"})
        parts = self.path.strip("/").split("/")
        if len(parts) == 2 and parts[0] == "notes":
            n = NOTES.get(parts[1])
            return self._send(200, n) if n else self._send(404, {"error": "not found"})
        if len(parts) == 3 and parts[:2] == ["v2", "notes"]:
            n = NOTES.get(parts[2])
            if not n: return self._send(404, {"error": "not found"})
            if n["owner"] != user: return self._send(403, {"error": "forbidden"})
            return self._send(200, n)
        self._send(404, {"error": "not found"})

if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
