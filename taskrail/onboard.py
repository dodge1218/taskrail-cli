"""taskrail onboard: one screen that shows every lane, whether it works, its limits, and the next step.

    python -m taskrail.onboard                 status of every account in router.json (no spend, no model calls)
    python -m taskrail.onboard --login NAME    guided browser login for a subscription lane (private window)
    python -m taskrail.onboard --json          machine-readable

Rules it keeps: it never reads or prints credentials (it only asks each CLI for its own login status, and
a cloud token probe is exit-code only); it never makes a paid or subscription model call; it opens a PRIVATE
Brave/Edge window (never Chrome) so existing browser sessions are not reused or changed; and it warns before
any login that would replace an existing session.
"""
from __future__ import annotations

import argparse, datetime, json, os, pathlib, re, shlex, shutil, subprocess, sys

from . import boundary, pools, router, routerconfig, routing
from .ledgerio import read_ledger, status as ledger_status

OK, WARN, NO, UNV = "[ OK ]", "[ !! ]", "[ -- ]", "[UNVERIFIED]"


def _run(cmd, env=None, timeout=45):
    try:
        p = subprocess.run(boundary.launchable(list(cmd)), env=env, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as ex:
        return 255, str(ex)


def _lane_env(acct, home):
    env = routing.clean_env(acct)
    if acct.get("home"):
        h = pathlib.Path(os.path.expanduser(acct["home"])); h = h if h.is_absolute() else home / h
        for var in ([acct["home_env"]] if isinstance(acct["home_env"], str) else acct["home_env"]):
            env[var] = str(h)
    return env


def _ledger(cfg, acct, home):
    return routing.acct_log(cfg, acct, home)


def _spent(rows, name):
    settled = {r.get("id") for r in rows if r.get("kind") == "settle"}
    return sum((r.get("usd") or 0) for r in rows if r.get("account", "free") == name
               and not (r.get("kind") == "reservation" and r.get("id") in settled))


def lane_status(cfg, name, home, run=_run):
    """Return {lane, kind, state(ok|warn|no|unverified), account, limit, next}. `run` is injectable for tests.
    A recorded auth failure always wins; a lane whose login could only be inferred (a credentials file, a command
    on PATH) is UNVERIFIED until a real run has succeeded."""
    acct = cfg["accounts"][name]
    if acct.get("kind") == "cli" and (not acct.get("cmd") or (acct.get("home") and not acct.get("home_env"))):
        return {"lane": name, "kind": "subscription CLI", "state": "no", "account": "not usable", "limit": "",
                "next": "this lane needs " + ("cmd" if not acct.get("cmd") else "home_env, the variable that names its login folder") + ", so every run is refused"}
    out = _lane_status(cfg, name, home, run)
    refused = refusals(cfg, name, home, live=run is _run) if out["state"] in ("ok", "unverified") else \
        routerconfig.model_problems(cfg, acct) if acct.get("kind") != "cli" and out["state"] == "no" else []
    if refused:
        out["state"] = "warn" if out["state"] != "no" else "no"
        out["next"] = "; ".join(filter(None, [out["next"], *refused]))
    st = pools.load(home)
    if cfg["accounts"][name].get("kind") == "cli":
        if pools.auth_failed(st, name):
            reason = st["accounts"][name].get("authReason") or "login rejected"
            out.update(state="no", account="auth failed: " + reason, next=f"re-login (python -m taskrail.onboard --login {name}); a later successful run clears this")
        elif out["state"] == "unverified" and pools.verified(st, name):
            out["state"] = "ok"; out["account"] += "; verified by a successful run"
        elif out["state"] == "unverified" and not out["next"]:
            out["next"] = "no run or probe has succeeded yet; run a minimal task on this lane to verify"
    return out


def refusals(cfg, name, home, live=True):
    """Why the router would refuse a run on this lane now, found with the router's own checks. No request is made."""
    a, log = cfg["accounts"][name], _ledger(cfg, cfg["accounts"][name], home)
    if a.get("kind") == "cli":
        try:
            if live:
                routing.check_cli(a, name, log, home)
            else:
                routing.cap_check(a, name, log)
        except (OverflowError, SystemExit) as ex:
            return [str(ex)]
        except (KeyError, TypeError, ValueError) as ex:
            return [f"its limits cannot be read ({type(ex).__name__}: {ex}), so every run is refused"]
        return []
    if a.get("provider", "openai") not in routerconfig.DEFAULT_URL:
        return [f"unknown provider {a['provider']!r} (openai or anthropic), so every run is refused"]
    out = routerconfig.model_problems(cfg, a)
    if out:
        return out
    ag = object.__new__(router.Agent)  # only what the budget check needs; no key is read
    ag.models, ag.account, ag.acct, ag.log, ag.free = cfg, name, a, log, bool(a.get("free"))
    ag.provider, ag.max_out = a.get("provider", "openai"), cfg.get("max_output_tokens_per_call", 8000)
    for tier, model in (a.get("tiers") or cfg["tiers"]).items():
        if routerconfig._is_note(tier):
            continue
        ag.model, ag.price = model, cfg["usd_per_1m"][model]
        try:
            ag.check(ag.max_out + 1000)
        except OverflowError as ex:
            out.append(f"tier {tier} is refused now: {ex}")
        except (KeyError, TypeError, ValueError) as ex:
            out.append(f"its limits cannot be read ({type(ex).__name__}: {ex}), so its runs are refused")
    return list(dict.fromkeys(out))


def _lane_status(cfg, name, home, run=_run):
    a = cfg["accounts"][name]
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    log = _ledger(cfg, a, home)
    rows = read_ledger(log, record=False)[0]
    out = {"lane": name, "kind": "", "state": "no", "account": "", "limit": "", "next": ""}
    if a.get("kind") != "cli":  # API key accounts
        prov = a.get("provider", "openai")
        keyvar = a.get("key_var") or ("ANTHROPIC_API_KEY" if prov == "anthropic" else "OPENAI_API_KEY")
        has = bool(os.environ.get(a.get("api_key_env", ""))) if a.get("api_key_env") else False
        if not has and a.get("env_file"):
            f = pathlib.Path(os.path.expanduser(str(a["env_file"]))); f = f if f.is_absolute() else home / f
            has = f.exists() and any(l.strip().removeprefix("export ").lstrip().startswith(keyvar + "=") for l in f.read_text(encoding="utf-8", errors="replace").splitlines())
        out["kind"] = f"{prov} API, pay-per-token" + (" (free tier)" if a.get("free") else "")
        out["state"] = "ok" if has else "no"
        out["account"] = "key present" if has else "no key"
        out["address"] = routerconfig.address(a)
        if a.get("limit") == "usd" or a.get("credit_usd"):
            out["limit"] = f"${_spent(rows, name):.2f} of ${a.get('credit_usd', 0):.2f} used (ledger, list-price derived)"
            if a.get("expires"):
                out["limit"] += f", expires {a['expires']}"
        elif a.get("limit", "none") == "none":
            out["limit"] = f"${_spent(rows, name):.4f} spent so far (ledger), NO cap set"
        elif a.get("limit") == "daily_token_cap":
            used = sum((r.get("in") or 0) + (r.get("out") or 0) for r in rows if r.get("account", "free") == name and r.get("date") == today)
            out["limit"] = f"{used / 1e6:.2f}M tokens today (caps in daily_token_cap)"
        if not has:
            out["next"] = f"add ${keyvar} via env var or env_file"
        st = ledger_status(log)
        if st["blocking"] and not a.get("free"):
            out["state"] = "warn"; out["next"] = "ledger flagged unreliable: paid calls blocked until reconciled (ledgerio accept)"
        return out

    cmd0 = pathlib.Path(a["cmd"][0]).stem
    host = routing.host_of(a, name)
    if host:
        rc, _ = routing.remote_probe(host, "command -v " + shlex.quote(a["cmd"][0]))
        exe = a["cmd"][0] if rc == 0 else None
        out["kind"] = f"subscription, $0 per call, runs on host {host!r}"
        run = lambda cmd, env=None, timeout=45: routing.remote_probe(host, shlex.join([a["cmd"][0]] + list(cmd[1:])), timeout)
    else:
        exe = boundary.which(a["cmd"][0])
    paid = bool(a.get("paid"))
    out["kind"] = ("PAID CLI lane (estimated per request)" if paid else "subscription, $0 per call")
    reqs = sum(1 for r in rows if r.get("account") == name and r.get("date") == today and r.get("kind") == "reservation")
    cap = a.get("cap")
    selfcap = f"self-set cap {reqs}/{cap} requests today" if cap else ""
    if not exe:
        out["next"] = (f"host {host!r} unreachable by ssh or {a['cmd'][0]!r} not installed there" if host
                       else f"install {a['cmd'][0]!r} or fix cmd")
        return out
    env = _lane_env(a, home)
    if cmd0 == "codex":
        rc, txt = run([exe, "login", "status"], env=env)
        t = txt.strip().splitlines()[0] if txt.strip() else ""
        if "ChatGPT" in t:
            out.update(state="ok", account="ChatGPT login", limit=("no provider meter; " + selfcap).strip("; "))
        elif "API key" in t:
            out.update(state="warn", account="API-key login (would BILL the API)", next=f"re-login with ChatGPT: taskrail onboard --login {name}")
        else:
            out.update(account="not logged in", next=f"taskrail onboard --login {name}")
    elif cmd0 == "agy":
        rc, txt = run([exe, "login", "--status"], env=env)
        m = re.search(r"Signed in as (\S+)", txt)
        if m:
            _, u = run([exe, "usage"], env=env)
            pc = [(l.split("\t")[1] if "\t" in l else l, re.findall(r"(\d+)%", l)) for l in u.splitlines() if "Gemini" in l]
            meter = "; ".join(f"{k.replace(' Limit Remaining', '')} {v[0]}% left" for k, v in pc if v)
            out.update(state="ok", account=m.group(1), limit=(meter + ("; " + selfcap if selfcap else "")).strip("; "))
            out["next"] = ("" if host else "note: agy holds ONE sign-in per Windows user, so a new login replaces this account")
        else:
            out.update(account="not signed in", next=(f"on your own terminal: ssh -t {host} agy login --no-browser" if host
                                                      else f"taskrail onboard --login {name}"))
    elif cmd0 == "node" and any("zcode" in x.lower() for x in a["cmd"]):
        f = pathlib.Path.home() / ".zcode" / "v2" / "credentials.json"
        out.update(state="unverified" if f.exists() else "no", account="Z.AI login file present (validity not tested)" if f.exists() else "not logged in",
                   limit=("no provider meter; " + selfcap).strip("; "), next="" if f.exists() else f"taskrail onboard --login {name}")
    elif paid:
        probe = a.get("auth_probe")  # {"cmd": [...gcloud...], "env_from_wrapper": true}; exit code only, output discarded
        state, note = "warn", "credential validity not checked (set auth_probe)"
        if probe:
            # a configured probe command (gcloud and the like) needs the owner's cloud credentials but never the approval-signing material
            penv = boundary.child_env("worker", scrub_secrets=False)
            if probe.get("env_from_wrapper") and pathlib.Path(exe).exists():
                for k, v in re.findall(r"(?im)^\s*set\s+\"?([A-Z_]+)=([^\"\r\n]*)", pathlib.Path(exe).read_text(encoding="utf-8", errors="replace")):
                    if v:
                        penv[k] = v
            rc, _ = run(probe["cmd"], env=penv)
            state, note = ("ok", "cloud credential valid") if rc == 0 else ("warn", "cloud credential EXPIRED or revoked (invalid_grant)")
        out.update(state=state, account=note,
                   limit=f"${_spent(rows, name):.2f} of ${a.get('credit_usd', 0):.2f} booked (ESTIMATE at ${a.get('usd_per_request', 0):.2f}/request; reconcile with the cloud bill)")
        if state != "ok":
            out["next"] = "re-run the cloud login (gcloud auth application-default login) as the project owner"
    else:
        out.update(state="unverified", account="command found (login not checkable)", limit=selfcap)
    return out


def render(rows):
    w = {"lane": 14, "kind": 36, "account": 44}
    lines = []
    for r in rows:
        mark = {"ok": OK, "warn": WARN, "no": NO, "unverified": UNV}[r["state"]]
        lines.append(f"{mark} {r['lane']:<{w['lane']}} {r['kind']}")
        lines.append(f"        account : {r['account']}")
        if r.get("address"):
            lines.append(f"        address : {r['address']} (receives the key)")
        if r["limit"]:
            lines.append(f"        limit   : {r['limit']}")
        if r["next"]:
            lines.append(f"        next    : {r['next']}")
    return "\n".join(lines)


def browser():
    """A private window in Brave or Edge, never Chrome. Returns an argv prefix or None."""
    cands = [(r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe", "--incognito"),
             (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "--inprivate"),
             (r"C:\Program Files\Microsoft\Edge\Application\msedge.exe", "--inprivate"),
             ("/usr/bin/brave-browser", "--incognito"), ("/usr/bin/microsoft-edge", "--inprivate"),
             ("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser", "--incognito"),
             ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "--inprivate")]
    for path, flag in cands:
        if pathlib.Path(path).exists():
            return [path, flag]
    return None


def login(cfg, name, home):
    a = cfg["accounts"][name]
    cmd0 = pathlib.Path(a["cmd"][0]).stem if a.get("kind") == "cli" else ""
    host = routing.host_of(a, name) if a.get("kind") == "cli" else None
    if host:
        if cmd0 != "agy":
            print(f"{name}: guided remote login is only built for agy; run the CLI's own login on {host}"); return 2
        if not sys.stdin.isatty():
            print(f"Run this yourself in a terminal (it needs your keyboard for the code):\n  python -m taskrail.onboard --login {name}\n"
                  f"or directly:  ssh -t {host} agy login --no-browser"); return 2
        print(f"Signing in the Google account that will live on host {host!r}. A private browser window opens; approve there,\n"
              f"then paste the code or callback URL it shows into THIS terminal. Nothing is sent to TaskRail or any chat.")
        br, launch_env = browser(), boundary.child_env("tool")  # neither ssh nor the browser needs a key TaskRail holds
        pr = subprocess.Popen([boundary.which("ssh"), "-t", host, "agy", "login", "--no-browser"], stdout=subprocess.PIPE, env=launch_env,
                              text=True, encoding="utf-8", errors="replace")
        opened = False
        for line in pr.stdout:
            line = line.rstrip()
            print("  " + re.sub(r"(code_challenge|state)=[^&\s]*", r"\1=...", line))
            m = re.search(r"https://accounts\.google\.com\S+", line)
            if m and br and not opened:
                subprocess.Popen(br + [m.group(0)], env=launch_env); opened = True
        pr.wait()
        return pr.returncode
    env = _lane_env(a, home)
    if a.get("home"):
        pathlib.Path(env[a["home_env"] if isinstance(a["home_env"], str) else a["home_env"][0]]).mkdir(parents=True, exist_ok=True)
    if cmd0 == "codex":
        argv = [boundary.which("codex"), "login", "--device-auth"]; url_re = r"https://\S+"
    elif cmd0 == "agy":
        print("NOTE: agy keeps ONE sign-in per Windows user. This replaces the account it is signed in to now.")
        argv = [boundary.which("agy"), "login"]; url_re = r"https://accounts\.google\.com\S+"
    elif cmd0 == "node" and any("zcode" in x.lower() for x in a["cmd"]):
        argv = [boundary.which("node"), next(x for x in a["cmd"] if "zcode" in x.lower()), "login", "zai"]; url_re = r"https://chat\.z\.ai\S+"
    else:
        print(f"{name}: no guided login for this lane type"); return 2
    br = browser()
    p = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    opened = False
    for line in p.stdout:
        line = re.sub(r"\x1b\[[0-9;]*m", "", line.rstrip())
        print("  " + line)
        m = re.search(url_re, line)
        if m and not opened and br:
            subprocess.Popen(br + [m.group(0)], env=boundary.child_env("tool")); opened = True
            print("  -> opened a PRIVATE browser window. Sign in there and approve; this window waits.")
    p.wait()
    return p.returncode


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="taskrail onboard", description=__doc__.split("\n")[0])
    ap.add_argument("--config"); ap.add_argument("--json", action="store_true"); ap.add_argument("--login", metavar="LANE")
    a = ap.parse_args(argv)
    cp = pathlib.Path(a.config or (pathlib.Path(os.environ.get("TASKRAIL_HOME") or pathlib.Path.home() / ".taskrail") / "router.json")).expanduser()
    if not cp.exists():
        ex = pathlib.Path(__file__).resolve().parent / "data" / "router.example.json"
        cp.parent.mkdir(parents=True, exist_ok=True)
        if ex.exists():
            shutil.copy(ex, cp); print(f"created {cp} from the example config; edit it, then re-run")
        else:
            print(f"no config at {cp}"); return 1
    try:
        cfg = json.loads(cp.read_text(encoding="utf-8"))
    except ValueError as ex:
        print(f"{cp} is not valid JSON ({ex}); the router refuses every run until it is corrected"); return 1
    home, bad = cp.parent, routerconfig.problems(cfg)
    if routerconfig.malformed(cfg):  # its lanes cannot be read
        print(json.dumps([{"lane": "router.json", "kind": "", "state": "no", "account": "", "limit": "", "next": "; ".join(bad)}], indent=2) if a.json else f"{cp}: {'; '.join(bad)}; the router refuses every run until this is corrected"); return 1
    if a.login:
        if a.login not in cfg["accounts"]:
            print(f"unknown lane {a.login!r}; known: {', '.join(cfg['accounts'])}"); return 2
        rc = login(cfg, a.login, home)
        print(render([lane_status(cfg, a.login, home)])); return rc
    rows = [lane_status(cfg, n, home) for n, v in cfg["accounts"].items() if not v.get("disabled")]
    st = pools.load(home)
    for r in rows:
        if pools.cooling(st, r["lane"]):
            r["state"] = "warn"; r["next"] = "cooling down after a limit: " + pools.describe(st, r["lane"])
        if bad:  # the router refuses the whole file, whichever lane is meant
            r["state"] = "warn" if r["state"] in ("ok", "unverified") else r["state"]
            r["next"] = "; ".join(filter(None, ["the router refuses router.json: " + "; ".join(bad), r["next"]]))
    if a.json:
        print(json.dumps(rows, indent=2)); return 0
    print(render(rows))
    if bad:
        print(f"\nThe router refuses every run until {cp} is corrected:\n  - " + "\n  - ".join(bad))
        return 0
    if not rows:
        print("No lane is set up or enabled, so the router has nothing to run on."); return 0
    default = cfg.get("default_account")
    if not cfg.get("policy") and default and default not in cfg["accounts"]:
        print(f"\ndefault_account {default!r} is not in accounts: a run without --account is refused.")
        return 0
    todo = [r for r in rows if r["state"] != "ok"]  # lanes that are OK never appear here
    print("\n" + (f"{len(todo)} lane(s) need attention (all optional, nothing blocks the others):" if todo else "All lanes are ready."))
    for r in todo:
        print(f"  - {r['lane']}: {r['next']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
