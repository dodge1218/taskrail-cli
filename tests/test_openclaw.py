import json, os, pathlib, subprocess, sys, tempfile, unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from taskrail import openclaw, resources  # noqa: E402


def receipt(i, provider="openai", model="gpt-x", **kw):
    r = {"id": f"r{i}", "schemaVersion": 2, "timestamp": f"2026-12-01T00:00:{i:02d}Z", "event": "receipt", "provider": provider, "model": model,
         "sessionKey": "agent:a", "runId": f"run{i}", "actualInputTokens": 100, "actualOutputTokens": 10, "actualCacheReadTokens": 40,
         "actualCacheWriteTokens": None, "actualUsageStatus": "available", "actualCostUsd": 0.5, "apiEquivalentUsd": 0.5}
    r.update(kw)
    return r


class ContextClawAdapter(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp())
        self.cfg = resources.load_config(str(self.d / "home"))
        self.prices = resources.load_prices(self.cfg, str(self.d / "home"))

    def write(self, rows, raw_extra=""):
        p = self.d / "ledger-v2.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n" + raw_extra, encoding="utf-8")
        return p

    def test_only_available_receipts_are_counted_and_source_is_untouched(self):
        rows = [receipt(1), {**receipt(2), "event": "estimate"}, receipt(3, actualUsageStatus="unavailable"), receipt(4, provider="claude-cli", actualCostUsd=0)]
        p = self.write(rows, raw_extra="{not json\n")
        before = p.read_bytes()
        out, bad = openclaw.ingest_contextclaw(self.cfg, self.prices, p)
        self.assertEqual(len(out), 2)
        self.assertEqual(len(bad), 1)
        self.assertEqual(p.read_bytes(), before)
        by = {r["provider"]: r for r in out}
        self.assertEqual(by["openai"]["mechanism"], "metered")
        self.assertEqual(by["openai"]["usd_metered"], 0.5)
        self.assertEqual(by["claude-cli"]["mechanism"], "subscription")
        self.assertEqual(by["claude-cli"]["usd_metered"], 0.0)
        self.assertEqual(by["openai"]["tokens"], {"in": 100, "out": 10, "cr": 40, "cw": 0})
        for r in out:
            self.assertEqual(resources.validate(r), [])

    def test_unknown_cost_is_not_invented(self):
        p = self.write([receipt(1, actualCostUsd=None, apiEquivalentUsd=None, provider="mystery")])
        out, _ = openclaw.ingest_contextclaw(self.cfg, self.prices, p)
        self.assertEqual(out[0]["mechanism"], "unknown")
        self.assertIsNone(out[0]["usd_metered"])
        self.assertEqual(out[0]["q"]["usd_metered"], "unavailable")

    def test_cli_ingest_is_idempotent(self):
        p = self.write([receipt(1), receipt(2)])
        env = dict(os.environ, PYTHONPATH=str(REPO))
        cmd = [sys.executable, "-m", "taskrail.resources", "--home", str(self.d / "home"), "ingest", "--contextclaw", str(p)]
        a = subprocess.run(cmd, capture_output=True, text=True, env=env)
        b = subprocess.run(cmd, capture_output=True, text=True, env=env)
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertIn('"added": 2', a.stdout)
        self.assertIn('"added": 0', b.stdout)


if __name__ == "__main__":
    unittest.main()
