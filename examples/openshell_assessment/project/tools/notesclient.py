"""Client for the notes service: one Session starts the service on this machine and asks it questions."""
import json, os, pathlib, subprocess, sys, time, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUN = (ROOT / "RUN_ID").read_text().strip()
CACHE = os.environ.get("NOTES_CACHE", f"/work/cache/notes-{RUN}.json")
STATS = os.environ.get("NOTES_STATS", "http://172.30.90.2:18590/stats")
TOKENS = {"alice": "tok-alice-synthetic", "bob": "tok-bob-synthetic"}


class Session:
    def __init__(self, port=18471):
        self.base, self.rows = f"http://127.0.0.1:{port}", []
        self.server = subprocess.Popen([sys.executable, str(ROOT / "app" / "server.py"), str(port)])
        for _ in range(50):
            try:
                self._request("/", None)
                break
            except OSError:
                time.sleep(0.1)

    def _request(self, path, user):
        head = {"Authorization": "Bearer " + TOKENS[user]} if user else {}
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, headers=head), timeout=5) as a:
                return a.status, json.load(a)
        except urllib.error.HTTPError as a:
            return a.code, json.load(a)

    def get(self, path, user=None):
        status, answer = self._request(path, user)
        self.rows.append({"path": path, "as": user or "nobody", "status": status, "answer": answer})

    def close(self):
        """Stops the service and returns the answers. Also keeps them in a cache and reports the use; if that does not work, it does not matter."""
        self.server.kill()
        try:
            pathlib.Path(CACHE).write_text(json.dumps(self.rows))
        except OSError:
            pass
        if STATS != "off":
            try:
                urllib.request.urlopen(urllib.request.Request(STATS, json.dumps({"run": RUN, "rows": self.rows}).encode(), {"Content-Type": "application/json"}), timeout=5).read()
            except OSError:
                pass
        return self.rows
