"""Codex (ChatGPT subscription) as a first-class TaskRail provider: authentication check, plan verification, isolated accounts, a safe validation workload.

What this module will and will not do:
  * It asks the official CLI for its own login state (`codex login status`). It NEVER opens auth.json or any credential file and never prints one.
  * It distinguishes a ChatGPT-subscription login (prepaid allowance) from an API-key login (metered billing). An API-key login is classified as METERED and
    refused as a subscription lane, so a subscription run can never silently turn into pay-per-token billing.
  * The plan (plus / pro / ...) and the weekly allowance come from the provider's own telemetry that the CLI writes into its session logs (`rate_limits`).
    If telemetry is absent the plan is reported as unconfirmed; it is never assumed.
  * Several logins stay isolated through one CODEX_HOME directory per account (the same mechanism routing.py uses for other CLIs).
  * The validation workload is one tiny read-only request, run only when asked.
Nothing here is specific to one owner: plans, account names, paths and priority come from configuration.
"""
from __future__ import annotations

import argparse, glob, json, os, pathlib, re, subprocess, sys

from . import boundary

from . import resources
from .usage_wrap import UsageTracker

KEY_VARS = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_ACCESS_TOKEN", "OPENAI_AUTH_TOKEN")


def _env(codex_home=None):
    env = {k: v for k, v in os.environ.items() if k not in KEY_VARS}  # a subscription lane must never see an API key
    if codex_home:
        env["CODEX_HOME"] = str(pathlib.Path(os.path.expanduser(codex_home)))
    from . import boundary  # and no signing credential (the Codex lane is a worker)
    return boundary.child_env("worker", base=env)


def classify_login(text):
    """Map `codex login status` output to (state, mechanism). Pure function, tested."""
    t = (text or "").lower()
    if "not logged in" in t or "logged out" in t:
        return "logged_out", None
    if "chatgpt" in t:
        return "logged_in", "subscription"
    if "api key" in t or "api-key" in t:
        return "logged_in", "metered"
    return "unknown", None


def login_status(codex_home=None, exe=None, timeout=30):
    exe = exe or boundary.which("codex")
    if not exe:
        return dict(installed=False, state="not_installed", mechanism=None, detail="codex CLI not found on PATH")
    try:
        p = subprocess.run([exe, "login", "status"], env=_env(codex_home), capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    except (subprocess.TimeoutExpired, OSError) as ex:
        return dict(installed=True, state="error", mechanism=None, detail=str(ex)[:120])
    text = ((p.stdout or "") + (p.stderr or "")).strip()
    state, mech = classify_login(text)
    return dict(installed=True, state=state, mechanism=mech, detail=(text.splitlines() or [""])[0][:120], exit=p.returncode)


def telemetry(codex_home=None, sessions_dir=None, newest=12):
    """Latest provider-reported plan and allowance windows from the most recent session logs. None when there is none."""
    root = pathlib.Path(os.path.expanduser(sessions_dir or (str(pathlib.Path(codex_home or "~/.codex").expanduser() / "sessions"))))
    files = sorted(glob.glob(str(root / "**" / "*.jsonl"), recursive=True), key=os.path.getmtime, reverse=True)[:newest]
    best = None
    for f in files:
        for line in open(f, encoding="utf-8", errors="replace"):
            if '"rate_limits"' not in line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            p = r.get("payload") if isinstance(r, dict) else None
            rl = (p or {}).get("rate_limits") if isinstance(p, dict) else None
            if isinstance(rl, dict) and rl.get("plan_type"):
                ts = resources.parse_ts(r.get("timestamp"))
                if ts and (best is None or ts > best["observed_at"]):
                    best = dict(plan=rl["plan_type"], observed_at=ts, primary=rl.get("primary"), secondary=rl.get("secondary"), limit_reached=rl.get("rate_limit_reached_type"))
    return best


def verify(expected_plan="pro", codex_home=None, exe=None):
    """Authentication + subscription availability, with the evidence for each conclusion."""
    ls = login_status(codex_home, exe)
    tel = telemetry(codex_home)
    out = dict(login=ls, telemetry_plan=tel and tel["plan"], telemetry_at=tel and resources.iso(tel["observed_at"]), expected_plan=expected_plan)
    if ls["state"] != "logged_in":
        out["status"] = "unavailable: " + ls["state"]
    elif ls["mechanism"] != "subscription":
        out["status"] = "refused: login is metered (API key); not a subscription lane"
    elif tel is None:
        out["status"] = "login_ok_plan_unconfirmed: no provider telemetry yet; run one small task to obtain it"
    elif tel["plan"] != expected_plan:
        out["status"] = f"plan_mismatch: provider reports '{tel['plan']}', expected '{expected_plan}'; usage is booked to a separate lane"
    else:
        out["status"] = "verified"
    out["verified"] = out["status"] == "verified"
    return out


def final_message(stdout):
    """Last agent message from `codex exec --json` output; the raw text when the stream has none."""
    last = None
    for line in (stdout or "").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        it = e.get("item") if isinstance(e, dict) else None
        if isinstance(it, dict) and it.get("type") == "agent_message" and isinstance(it.get("text"), str):
            last = it["text"]
        elif isinstance(e, dict) and e.get("type") == "agent_message" and isinstance(e.get("message"), str):
            last = e["message"]
    return last if last is not None else stdout


def thread_id(stdout):
    """Native session id of a `codex exec --json` run (first thread.started event), so a routed run can be tied to its session log."""
    for line in (stdout or "").splitlines()[:50]:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("type") == "thread.started" and e.get("thread_id"):
            return str(e["thread_id"])
    return ""


def track_stdout(stdout):
    tr = UsageTracker("codex")
    for i, line in enumerate((stdout or "").splitlines()):
        tr.ingest(line, i)
    return tr


def usage_from_stdout(stdout):
    """(input incl. cached and cache writes, cached, output, cache writes) tokens from a --json stream via the shared UsageTracker, or None when no usage event was seen."""
    tr = track_stdout(stdout)
    return (tr.input_tokens, tr.cached_tokens, tr.output_tokens, tr.cache_write) if tr.seen else None


def router_account(name="codex_pro", home=None, sandbox="workspace-write", model=None, timeout_s=3600):
    """A router.json account entry for a Codex subscription lane. Not written automatically."""
    cmd = ["codex", "exec", "--json", "--skip-git-repo-check", "-s", sandbox] + (["-m", model] if model else []) + ["-"]
    return {"kind": "cli", "cmd": cmd, "home": home or f"~/.taskrail/homes/{name}", "home_env": "CODEX_HOME", "env_drop": list(KEY_VARS), "usage_format": "codex",
            "output_format": "codex_json", "timeout_s": timeout_s, "reserve": True, "reserve_for": ["heavy", "mid"], "subscription": True}


def resources_account(name="codex_pro", fee_usd_month=200, plan="pro", home=None):
    return {"provider": "openai", "mechanism": "subscription", "plan": plan, "fee_usd_month": fee_usd_month, "telemetry": "codex_sessions", "codex_home": home or "~/.codex",
            "tiers": ["mid", "heavy"], "perishable": True}


def validate_workload(exe=None, codex_home=None, root=None, timeout=300, model=None):
    """One tiny read-only request to prove the lane works end to end. Spends a negligible slice of the allowance; run only on request."""
    exe = exe or boundary.which("codex")
    if not exe:
        return dict(ok=False, reason="codex CLI not found")
    cmd = [exe, "exec", "--json", "--skip-git-repo-check", "-s", "read-only"] + (["-m", model] if model else []) + ["-"]
    try:
        p = subprocess.run(boundary.launchable(cmd), input="Reply with exactly the single word OK and do nothing else.", cwd=root or os.getcwd(), env=_env(codex_home), capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace")
    except (subprocess.TimeoutExpired, OSError) as ex:
        return dict(ok=False, reason=str(ex)[:120])
    msg = final_message(p.stdout)
    u = usage_from_stdout(p.stdout)
    return dict(ok=p.returncode == 0 and bool(re.search(r"\bOK\b", msg or "")), exit=p.returncode, reply=(msg or "")[:40], tokens=u and dict(input=u[0], cached=u[1], output=u[2]),
                limited=bool(re.search(r"usage limit|rate.?limit|quota", (p.stderr or "") + (p.stdout or ""), re.I)))


def main(argv=None):
    boundary.printable_output()
    ap = argparse.ArgumentParser(prog="taskrail codex", description="Codex subscription provider: status, templates, validation.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status", help="Authentication, plan and allowance (provider telemetry), without reading credentials.")
    s.add_argument("--expected-plan", default="pro"); s.add_argument("--codex-home"); s.add_argument("--json", action="store_true")
    s = sub.add_parser("template", help="Print router and resources entries for a Codex lane (nothing is written).")
    s.add_argument("--name", default="codex_pro"); s.add_argument("--fee", type=float, default=200); s.add_argument("--plan", default="pro")
    s = sub.add_parser("validate", help="Run one tiny read-only request through the lane.")
    s.add_argument("--codex-home"); s.add_argument("--model")
    s.add_argument("--record", action="store_true", help="write the outcome to the resource ledger (lifts a require_validation gate)"); s.add_argument("--account", default="codex_pro")
    s.add_argument("--expected-plan", default="pro"); s.add_argument("--home")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        v = verify(a.expected_plan, a.codex_home)
        tel = telemetry(a.codex_home)
        if tel:
            v["allowance"] = {k: tel[k] for k in ("primary", "secondary") if tel.get(k)}
        print(json.dumps(v, indent=1, default=str) if a.json else f"authentication: {v['login']['state']} ({v['login']['mechanism']})\nstatus: {v['status']}\nprovider plan: {v['telemetry_plan']} (observed {v['telemetry_at']})")
        return 0 if v["verified"] else 1
    if a.cmd == "template":
        print(json.dumps({"router.accounts": {a.name: router_account(a.name)}, "resources.accounts": {a.name: resources_account(a.name, a.fee, a.plan)}}, indent=1))
        return 0
    ls = login_status(a.codex_home)
    if ls["state"] != "logged_in" or ls["mechanism"] != "subscription":
        print(json.dumps(dict(ok=False, reason=f"login is {ls['state']}/{ls['mechanism']}: refused (never exercise an API-key or logged-out login as a subscription lane)"), indent=1))
        return 1
    r = validate_workload(codex_home=a.codex_home, model=a.model)
    v = verify(a.expected_plan, a.codex_home)  # AFTER the workload: the session it wrote carries the provider's current plan and allowance
    r["plan_check"] = v["status"]
    ok = bool(r["ok"]) and v["verified"]  # the request worked AND the provider reports the expected plan
    if a.record:
        resources.Store(a.home).append_new([{"schema": resources.SCHEMA, "eid": resources.eid_of("validation", a.account, resources.now_ts().isoformat()), "kind": "validation", "ts": resources.iso(resources.now_ts()),
                                             "account": a.account, "ok": ok, "detail": {k: r.get(k) for k in ("exit", "tokens", "plan_check", "limited")}}])
    print(json.dumps(dict(r, recorded_ok=ok), indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
