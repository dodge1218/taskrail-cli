"""Controlled before/after: fixed-prefix size of a Claude Code call with default config vs lean config.
Same model, same prompt, same empty working dir, interleaved order. Success = exact output match (independent check).
Records numbers only. Subscription auth, no API key (env scrubbed). n is tiny: this measures a deterministic
quantity (prefix tokens), not a distribution."""
import json, os, subprocess, tempfile, time
ARMS = {"A_default": [], "B_lean": ["--strict-mcp-config", "--disable-slash-commands"]}
ORDER = ["A_default", "B_lean", "B_lean", "A_default", "A_default", "B_lean"]
PROMPT = "Reply with the single word OK."
env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_")}
rows = []
with tempfile.TemporaryDirectory() as wd:
    for i, arm in enumerate(ORDER):
        cmd = ["claude", "-p", PROMPT, "--model", "haiku", "--output-format", "json", "--no-session-persistence"] + ARMS[arm]
        t0 = time.time()
        try:
            r = subprocess.run(cmd, cwd=wd, env=env, capture_output=True, text=True, timeout=240, shell=(os.name == "nt"))
            d = json.loads(r.stdout) if r.stdout.strip() else {}
            err = None if r.returncode == 0 else f"rc={r.returncode}"
        except Exception as e:
            d, err = {}, type(e).__name__
        u = d.get("usage") or {}
        ctx = sum(u.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        rows.append(dict(run=i, arm=arm, error=err, context_tokens=ctx, fresh=u.get("input_tokens", 0),
                         cache_write=u.get("cache_creation_input_tokens", 0), cache_read=u.get("cache_read_input_tokens", 0),
                         output=u.get("output_tokens", 0), api_equiv_usd=d.get("total_cost_usd"), duration_ms=d.get("duration_ms"),
                         wall_s=round(time.time() - t0, 1), num_turns=d.get("num_turns"),
                         success=(str(d.get("result", "")).strip().rstrip(".").upper() == "OK")))
        print(json.dumps(rows[-1]), flush=True)
json.dump(rows, open("prefix_experiment.json", "w"), indent=1)
