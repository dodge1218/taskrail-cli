"""Account routing and subscription-CLI workers for the TaskRail router.

Routing is a deterministic rule list, not a model call. Per tier, `policy` is an ordered list of
account names. For each task the router walks the list, skips accounts that fail a hard filter,
then takes the first one with headroom (the same per-account check the API path uses). Every
decision, with the reason each skipped account was skipped, is appended to route.jsonl next to
the spend ledger.

Account fields used here (all optional):
  reserve: true         premium lane. Only eligible when --tier is in reserve_for (default ["heavy"]).
  reserve_for: [...]    tiers allowed to reach a reserved account.
  shared_data: true     provider may keep/train on prompts (e.g. a free-tier key). Only eligible when
                        the config sets "allow_shared_data": true, and never with --private.
  kind: "cli"           a subscription CLI run as a subprocess (no API key, no per-token meter).
    cmd: [argv...]      the vendor CLI plus its flags and model choice. The task text goes to stdin,
                        or into a temp file if an argv element contains "{task_file}" ("{task_dir}" is its
                        folder, for CLIs that need the directory allowed). Use the file form for CLIs that ignore stdin. No shell is used.
    home, home_env      per-account login directory, exported to the CLI as $home_env, so two logins
                        of the same CLI (two Gemini accounts) never overwrite each other.
    limit: "requests_per_day", cap: N
    env_set: {K: V}     variables to set after scrubbing (e.g. GOOGLE_GENAI_USE_GCA=true to force the subscription login).
    env_drop / env_keep extra names to remove / to exempt from the scrub (see clean_env).
    timeout_s: N        wall-clock limit (default 1800).
  A deliberately PAID CLI lane (e.g. a Vertex-backed wrapper) must say so:
    paid: true, allow_paid_wrapper: true   (the wrapper guard is only lifted for paid lanes)
    spend_log: "own.jsonl"                 its own ledger, so damage elsewhere never blocks it and vice versa
    credit_usd + usd_per_request           hard cap; a CLI reports no tokens, so each request is booked at this
                                           ESTIMATE (rows carry billing="estimate"; reconcile with the cloud bill)
  host: "box1"           run the CLI on another machine over ssh (an ssh alias from ~/.ssh/config). That machine's own
                        login is the account, so two Gemini logins live on two hosts. The task is copied to a private
                        temp dir there, the secret/paid env is scrubbed there, the dir is removed afterwards. Remote
                        lanes cannot be paid lanes (the wrapper guard cannot inspect a remote file).
  pools (config): {"gemini": ["agy_box1", "agy_box2"]}, used by name in policy; see pools.py.
Once a CLI worker has started, TaskRail does not fall through to another account: the CLI may have
changed files and a second worker would repeat or collide with that work.
"""
from __future__ import annotations

import datetime, json, os, pathlib, re, shlex, shutil, subprocess, sys, tempfile, uuid

from . import pools
from .ledgerio import LedgerUnreliable, append_line, read_ledger, require_reliable

# A subscription worker must never be able to bill an API key or a cloud project. Before launch the
# environment is scrubbed of: anything named like a key/token/secret, the Vertex/gcloud switches, and the
# account's own list (env_drop). The account's env_set is applied after (e.g. GOOGLE_GENAI_USE_GCA=true).
SECRET_NAME = re.compile(r"(API_?KEY|ACCESS_?KEY|SECRET|TOKEN|PASSWORD|CREDENTIALS)$", re.I)
PAID_SWITCHES = ("GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_PROJECT_ID",
                 "GOOGLE_CLOUD_LOCATION", "CLOUDSDK_CORE_PROJECT", "CLOUDSDK_CONFIG")
# A wrapper script (.cmd/.bat/.ps1/.sh) that sets any of these would silently turn a subscription login
# into pay-per-use billing; such a command is refused instead of launched.
WRAPPER_PAID = re.compile(r"GOOGLE_GENAI_USE_VERTEXAI[ \t]*=[ \t]*\"?true|GOOGLE_APPLICATION_CREDENTIALS|"
                          r"(API_?KEY|AUTH_TOKEN)[ \t]*=[ \t]*[^\s\"]", re.I)


def clean_env(acct):
    drop = set(PAID_SWITCHES) | set(acct.get("env_drop", []))
    keep = set(acct.get("env_keep", []))
    env = {k: v for k, v in os.environ.items()
           if k in keep or not (k in drop or SECRET_NAME.search(k))}
    env.update({k: str(v) for k, v in (acct.get("env_set") or {}).items()})
    return env


def refuse_paid_wrapper(exe, name):
    if pathlib.Path(exe).suffix.lower() in (".cmd", ".bat", ".ps1", ".sh"):
        try:
            text = pathlib.Path(exe).read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError:
            return
        m = WRAPPER_PAID.search(text)
        if m:
            raise OverflowError(f"account {name}: {pathlib.Path(exe).name} sets paid credentials ({m.group(0)[:40]!r}); "
                                f"point cmd at the real binary, not this wrapper")


HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=30"]
SECRET_ERE = "(API_?KEY|ACCESS_?KEY|SECRET|TOKEN|PASSWORD|CREDENTIALS)$"


def host_of(acct, name):
    h = acct.get("host")
    if h is None:
        return None
    if not isinstance(h, str) or not HOST_RE.match(h):
        raise SystemExit(f"account {name}: host must be a plain ssh alias, got {h!r}")
    if acct.get("paid"):
        raise SystemExit(f"account {name}: a remote lane cannot be a paid lane")
    return h


def _word(arg):
    """One shell word for the remote script; {task_file}/{task_dir} become the remote temp paths."""
    out = []
    for piece in re.split(r"(\{task_file\}|\{task_dir\})", arg):
        if piece == "{task_file}":
            out.append('"$T"')
        elif piece == "{task_dir}":
            out.append('"$D"')
        elif piece:
            out.append(shlex.quote(piece))
    return "".join(out) or "''"


def remote_script(acct):
    """POSIX sh run on the remote host: temp dir, scrubbed env, the CLI, cleanup. Task text arrives on stdin."""
    argv = list(acct["cmd"])
    file_mode = any("{task_file}" in a or "{task_dir}" in a for a in argv)
    drop = list(PAID_SWITCHES) + list(acct.get("env_drop", []))
    env_kw = " ".join(f"-u {shlex.quote(k)}" for k in drop if k not in set(acct.get("env_keep", [])))
    env_kw += "".join(f" {shlex.quote(k)}={shlex.quote(str(v))}" for k, v in (acct.get("env_set") or {}).items())
    keep = "|".join(re.escape(k) for k in acct.get("env_keep", []))
    scrub = (f"for v in $(env | sed -n 's/=.*//p' | grep -E -i {shlex.quote(SECRET_ERE)}"
             + (f" | grep -v -x -E {shlex.quote(keep)}" if keep else "") + "); do unset \"$v\"; done")
    run = "env " + env_kw + " " + " ".join(_word(a) for a in argv)
    run += " < /dev/null" if file_mode else ' < "$T"'
    return ('D=$(mktemp -d) || exit 97; trap \'rm -rf "$D"\' EXIT; T="$D/task.md"; cat > "$T"; cd "$D" || exit 97; '
            + scrub + "; " + run)


def ssh_argv(host, remote_cmd):
    exe = shutil.which("ssh")
    if not exe:
        raise OverflowError("ssh not found on PATH (needed for a remote lane)")
    return [exe] + SSH[1:] + [host, remote_cmd]


def remote_run(host, acct, task_text, timeout):
    script = remote_script(acct)
    return subprocess.run(ssh_argv(host, "sh -c " + shlex.quote(script)), input=task_text, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout)


def remote_probe(host, line, timeout=30):
    """Run a fixed read-only command on the host (exe check, login status, meter). Returns (rc, text)."""
    try:
        p = subprocess.run(ssh_argv(host, line), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 255, "timed out"


def eligible(cfg, tier, private=False, state=None):
    """Walk cfg['policy'][tier]; return (usable names in order, [(name, reason) skipped])."""
    ok, skipped = [], []
    state = state if state is not None else {"accounts": {}}
    for name in pools.expand(cfg, (cfg.get("policy") or {}).get(tier, []), state):
        acct = (cfg.get("accounts") or {}).get(name)
        if acct is None:
            skipped.append((name, "not defined in accounts"))
        elif acct.get("disabled"):
            skipped.append((name, "disabled"))
        elif pools.auth_failed(state, name):
            skipped.append((name, "auth failed: " + (state["accounts"][name].get("authReason") or "login rejected")))
        elif pools.cooling(state, name):
            skipped.append((name, pools.describe(state, name)))
        elif acct.get("reserve") and tier not in acct.get("reserve_for", ["heavy"]):
            skipped.append((name, f"reserved for {acct.get('reserve_for', ['heavy'])}"))
        elif acct.get("shared_data") and (private or not cfg.get("allow_shared_data")):
            skipped.append((name, "shared-data account (needs allow_shared_data and no --private)"))
        else:
            ok.append(name)
    if cfg.get("economic_routing") and ok:  # opt-in: order by prepaid capacity, expiry and cash cost; metered lanes need allow_metered
        from . import resources
        ok, skipped = resources.apply_economics(cfg, ok, skipped, tier)
    return ok, skipped


def acct_log(cfg, acct, home):
    p = pathlib.Path(os.path.expanduser(acct.get("spend_log") or cfg.get("spend_log", "spend.jsonl")))
    return p if p.is_absolute() else home / p


def ledger_rows(log):
    return read_ledger(log)[0]


def requests_today(log, account):
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    return sum(1 for r in ledger_rows(log)
               if r.get("account") == account and r.get("date") == today and r.get("kind") == "reservation")


def meter_remaining(acct, name, home):
    """Run the lane's provider usage command (e.g. `agy usage`) with the lane's own login and return the
    lowest 'NN%' among lines matching meter.match. Raises OverflowError below meter.min_remaining_pct."""
    m = acct["meter"]
    env = clean_env(acct)
    if acct.get("home"):
        h = pathlib.Path(os.path.expanduser(acct["home"])); h = h if h.is_absolute() else home / h
        for var in ([acct["home_env"]] if isinstance(acct["home_env"], str) else acct["home_env"]):
            env[var] = str(h)
    host = host_of(acct, name)
    if host:
        rc, text = remote_probe(host, shlex.join(m["cmd"]), timeout=60)
        p = subprocess.CompletedProcess(m["cmd"], rc, text, "")
    else:
        exe = shutil.which(m["cmd"][0])
        if not exe:
            raise OverflowError(f"account {name}: meter command {m['cmd'][0]!r} not found")
        p = subprocess.run([exe] + list(m["cmd"][1:]), env=env, capture_output=True, text=True, timeout=60,
                           encoding="utf-8", errors="replace")
    pat = re.compile(m.get("match", "."))
    pcts = [int(x) for line in p.stdout.splitlines() if pat.search(line) for x in re.findall(r"(\d+)%", line)]
    if p.returncode != 0 or not pcts:
        raise OverflowError(f"account {name}: usage meter unreadable (exit {p.returncode}); not signed in?")
    low = min(pcts)
    if low < m.get("min_remaining_pct", 10):
        raise OverflowError(f"account {name}: provider meter shows {low}% remaining (< {m.get('min_remaining_pct', 10)}% floor)")
    return low


def cap_check(acct, name, log):
    """Budget and request-count limits for one CLI lane. Pure reads, safe to run inside the ledger lock."""
    if acct.get("paid"):
        try:
            haircut = require_reliable(log, free=False)  # paid lane: its own ledger must be trustworthy
        except LedgerUnreliable as ex:
            raise OverflowError(str(ex))
        if acct.get("credit_usd") is None or acct.get("usd_per_request") is None:
            raise SystemExit(f"account {name}: a paid CLI lane needs credit_usd and usd_per_request (its own budget)")
        rows = ledger_rows(log)
        settled = {r.get("id") for r in rows if r.get("kind") == "settle"}
        spent = haircut + sum((r.get("usd") or 0) for r in rows if r.get("account") == name
                              and not (r.get("kind") == "reservation" and r.get("id") in settled))
        if spent + float(acct["usd_per_request"]) > float(acct["credit_usd"]):
            raise OverflowError(f"account {name}: budget ${acct['credit_usd']:.2f} would be exceeded (booked ${spent:.4f}, estimate basis)")
    if acct.get("limit") == "requests_per_day":
        used, cap = requests_today(log, name), int(acct["cap"])
        if used >= cap:
            raise OverflowError(f"account {name}: {used}/{cap} requests used today")


def check_cli(acct, name, log, home=None):
    if acct.get("allow_paid_wrapper") and not acct.get("paid"):
        raise SystemExit(f"account {name}: allow_paid_wrapper requires paid: true (a subscription lane may never use a paid wrapper)")
    cap_check(acct, name, log)
    host = host_of(acct, name)
    if host:
        rc, _ = remote_probe(host, "command -v " + shlex.quote(acct["cmd"][0]))
        if rc != 0:
            raise OverflowError(f"account {name}: host {host!r} unreachable or {acct['cmd'][0]!r} not installed there")
        exe = acct["cmd"][0]
    else:
        exe = shutil.which(acct["cmd"][0])
        if not exe:
            raise OverflowError(f"account {name}: command {acct['cmd'][0]!r} not found on PATH")
        if not acct.get("allow_paid_wrapper"):
            refuse_paid_wrapper(exe, name)
    if acct.get("meter") and home is not None:
        meter_remaining(acct, name, home)  # respect the provider's own usage limits before dispatching
    return exe


def run_cli(cfg, name, task_text, root, log, label, home):
    """Run one subscription-CLI request. Returns (exit_code, stdout). Raises OverflowError before
    starting if the account is capped or its CLI is missing."""
    acct = cfg["accounts"][name]
    exe = check_cli(acct, name, log, home)
    if acct.get("file_tools_only_note"):
        task_text = task_text.rstrip() + "\n\n" + str(acct["file_tools_only_note"]) + "\n"
    host = host_of(acct, name)
    env = clean_env(acct)
    if acct.get("home") and not host:
        if not acct.get("home_env"):
            raise SystemExit(f"account {name}: 'home' needs 'home_env' (the env var the CLI reads its login dir from)")
        h = pathlib.Path(os.path.expanduser(acct["home"]))
        h = h if h.is_absolute() else home / h
        h.mkdir(parents=True, exist_ok=True)
        for var in ([acct["home_env"]] if isinstance(acct["home_env"], str) else acct["home_env"]):
            env[var] = str(h)
    argv, tmp = [exe] + list(acct["cmd"][1:]), None
    if not host and any("{task_file}" in a for a in argv):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
        tmp.write(task_text); tmp.close()
        argv = [a.replace("{task_file}", tmp.name).replace("{task_dir}", str(pathlib.Path(tmp.name).parent)) for a in argv]
    rid, now = uuid.uuid4().hex, datetime.datetime.now(datetime.timezone.utc)
    base = {"date": now.date().isoformat(), "ts": now.isoformat(timespec="seconds"), "account": name,
            "model": "cli:" + pathlib.Path(acct["cmd"][0]).stem, "label": label, "id": rid}
    # the reservation is written first and counts as one request even if the process dies or times out
    est = float(acct.get("usd_per_request", 0.0)) if acct.get("paid") else 0.0
    extra = {"billing": "estimate"} if acct.get("paid") else {}
    append_line(log, json.dumps({**base, "kind": "reservation", "in": 0, "cached": 0, "out": 0,
                                 "web_searches": 0, "usd": est, "requests": 1, **extra}),
                precheck=lambda: cap_check(acct, name, log))  # check + reserve are one atomic step
    pools.mark_used(home, name)
    try:
        if host:
            p = remote_run(host, acct, task_text, acct.get("timeout_s", 1800))
        else:
            from .shell import run_tree  # kills the whole tree on timeout (a plain run() would hang on Windows and orphan children on POSIX)
            p = run_tree(argv, input=None if tmp else task_text, cwd=root, env=env, timeout=acct.get("timeout_s", 1800))
    finally:
        if tmp:
            os.unlink(tmp.name)
    rc, out, err = p.returncode, p.stdout or "", p.stderr or ""
    silent = rc == 0 and not out.strip()  # exit 0 with nothing on stdout is a failed run, never a success
    if silent:
        rc = 70
    text = err + out
    if pools.looks_auth_failure(rc, text):
        pools.mark_auth_failed(home, name, (_auth_line(text) or "auth failure"))
    elif pools.looks_limited(rc, text):
        pools.mark_limited(home, name, text.strip().splitlines()[-1] if text.strip() else "limit")
    elif rc == 0:
        pools.mark_ok(home, name)
    tin = tcached = tout = 0
    if acct.get("usage_format") == "codex":  # a --json stream carries real token counts: book them instead of zeros
        from . import codexpro
        u = codexpro.usage_from_stdout(out)
        if u:
            tin, tcached, tout = u
            extra = {**extra, "usage": "observed", "family": "codex", "native_session": codexpro.thread_id(out)}
    if acct.get("output_format") == "codex_json":
        from . import codexpro
        out = codexpro.final_message(out)
    append_line(log, json.dumps({**base, "kind": "settle", "in": tin, "cached": tcached, "out": tout, "web_searches": 0,
                                 "usd": est, "requests": 1, "exit": rc, **({"silent": True} if silent else {}), **extra}))
    if rc != 0 and err:
        print(err[-2000:], file=sys.stderr)
    elif silent:
        print(f"{name}: exit 0 but empty output; treated as failure (exit 70)", file=sys.stderr)
    return rc, out


def _auth_line(text):
    for line in text.splitlines():
        if pools.AUTH_HINT.search(line):
            return line.strip()[:200]
    return ""


def route_and_run(a, cfg, cfg_path, run_api, make_agent):
    """Pick the first eligible account with headroom and run the task on it.
    run_api(agent, args) runs the API tool loop; make_agent(args) builds an Agent (may SystemExit)."""
    import copy
    home = cfg_path.parent
    log = pathlib.Path(os.path.expanduser(cfg.get("spend_log", "spend.jsonl")))
    log = log if log.is_absolute() else home / log
    names, skipped = eligible(cfg, a.tier, getattr(a, "private", False), pools.load(home))
    task_text = pathlib.Path(a.task).read_text(encoding="utf-8")
    label = f"{pathlib.Path(a.root).resolve().name}/{a.task}"
    chosen = None
    rc = 1
    for name in names:
        acct = cfg["accounts"][name]
        try:
            if acct.get("kind") == "cli":
                log = acct_log(cfg, acct, home)
                check_cli(acct, name, log, home)
                chosen = name
                print(f"route: {name} (cli) tier={a.tier}", file=sys.stderr)
                _log_route(home, cfg, label, a.tier, chosen, skipped)
                try:
                    rc, out = run_cli(cfg, name, task_text, a.root, log, label, home)
                except subprocess.TimeoutExpired:
                    print(f"STOPPED: {name} timed out (the request is still counted)")
                    return 124
                print(out)
                return rc
            a2 = copy.copy(a); a2.account = name
            ag = make_agent(a2)
            ag.check(len(task_text) // 3 + ag.max_out)
            chosen = name
            print(f"route: {name} ({ag.model}) tier={a.tier}", file=sys.stderr)
            _log_route(home, cfg, label, a.tier, chosen, skipped)
            return run_api(ag, a2)
        except OverflowError as ex:
            skipped.append((name, str(ex)))
        except SystemExit as ex:
            if chosen:  # the worker itself exited after starting: not a routing skip
                raise
            skipped.append((name, str(ex)))
    _log_route(home, cfg, label, a.tier, None, skipped)
    why = "; ".join(f"{n}: {r}" for n, r in skipped) or f"policy has no accounts for tier {a.tier!r}"
    print(f"STOPPED: no account available for tier {a.tier} ({why})")
    return 3


def _log_route(home, cfg, label, tier, chosen, skipped):
    log = pathlib.Path(os.path.expanduser(cfg.get("route_log", "route.jsonl")))
    log = log if log.is_absolute() else home / log
    now = datetime.datetime.now(datetime.timezone.utc)
    append_line(log, json.dumps({"ts": now.isoformat(timespec="seconds"), "label": label, "tier": tier,
                                 "chosen": chosen, "skipped": [{"account": n, "reason": r} for n, r in skipped]}))


def run_explicit(a, cfg, cfg_path, name):
    """--account NAME for a CLI account: no policy, no fall-through; every guard in check_cli still applies."""
    home = cfg_path.parent
    acct = cfg["accounts"][name]
    if acct.get("disabled"):
        raise SystemExit(f"account {name} is disabled in the config")
    log = acct_log(cfg, acct, home)
    task_text = pathlib.Path(a.task).read_text(encoding="utf-8")
    label = f"{pathlib.Path(a.root).resolve().name}/{a.task}"
    try:
        check_cli(acct, name, log, home)
        rc, out = run_cli(cfg, name, task_text, a.root, log, label, home)
    except OverflowError as ex:
        print(f"STOPPED: {ex}")
        return 3
    except subprocess.TimeoutExpired:
        print(f"STOPPED: {name} timed out (the request is still counted)")
        return 124
    print(out)
    return rc


def describe(cfg, name, home):
    """What a CLI lane will actually run with (names only, never values)."""
    acct = cfg["accounts"][name]
    env = clean_env(acct)
    removed = sorted(k for k in os.environ if k not in env)
    h = None
    if acct.get("home"):
        h = pathlib.Path(os.path.expanduser(acct["home"])); h = h if h.is_absolute() else home / h
    out = {"account": name, "paid": bool(acct.get("paid")), "ledger": str(acct_log(cfg, acct, home)),
           "exe": shutil.which(acct["cmd"][0]), "login_dir_env": acct.get("home_env"), "login_dir": str(h) if h else None,
           "login_dir_exists": bool(h and h.exists()), "env_set": sorted((acct.get("env_set") or {})),
           "env_removed_from_parent": removed,
           "vertex_vars_present_in_child": sorted(k for k in PAID_SWITCHES + ("GOOGLE_APPLICATION_CREDENTIALS", "GEMINI_API_KEY") if env.get(k)),
           "wrapper_guard": "n/a"}
    exe = out["exe"]
    if exe:
        try:
            refuse_paid_wrapper(exe, name)
            out["wrapper_guard"] = "clean" if not acct.get("allow_paid_wrapper") else "paid wrapper allowed (paid lane)"
        except OverflowError:
            out["wrapper_guard"] = "REFUSED" if not acct.get("allow_paid_wrapper") else "paid wrapper allowed (paid lane)"
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(prog="python -m taskrail.routing")
    ap.add_argument("cmd", choices=["check"])
    ap.add_argument("account")
    ap.add_argument("--config")
    a = ap.parse_args()
    cp = pathlib.Path(a.config or (pathlib.Path(os.environ.get("TASKRAIL_HOME") or pathlib.Path.home() / ".taskrail") / "router.json"))
    print(json.dumps(describe(json.loads(cp.read_text(encoding="utf-8")), a.account, cp.parent), indent=2))
