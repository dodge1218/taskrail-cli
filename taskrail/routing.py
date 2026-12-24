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
                        temp dir there, the secret/paid env is scrubbed there, the dir is removed afterwards. The command and
                        what it started are stopped there when it ends, at the time limit, and when TaskRail is
                        stopped, killed or disconnected. Remote
                        lanes cannot be paid lanes (the wrapper guard cannot inspect a remote file).
  pools (config): {"gemini": ["agy_box1", "agy_box2"]}, used by name in policy; see pools.py.
Once a CLI worker has started, TaskRail does not fall through to another account: the CLI may have
changed files and a second worker would repeat or collide with that work.
"""
from __future__ import annotations

import contextlib, datetime, json, os, pathlib, re, shlex, subprocess, sys, tempfile, threading, uuid

from . import boundary, money, pools, usagefile
from .ledgerdb import owner, owner_gone
from .ledgerio import LedgerUnreliable, append_line, read_ledger, require_reliable

# A subscription worker must never be able to bill an API key or a cloud project. Before launch the
# environment is scrubbed of: anything named like a key/token/secret, the Vertex/gcloud switches, and the
# account's own list (env_drop). The account's env_set is applied after (e.g. GOOGLE_GENAI_USE_GCA=true).
SECRET_NAME = boundary.SECRET_NAME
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
    # A lane is a worker: TaskRail's signing key and seal directory never reach it (env_keep cannot exempt them),
    # and it is marked so human decisions refuse to run inside it.
    return boundary.child_env("worker", env, scrub_secrets=False)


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


# Runs on the remote host. TaskRail keeps the connection's input open while the command runs, so end of input means that TaskRail
# stopped, was killed or lost the connection: the command and everything it started is then stopped. The timer covers a
# connection that disappears without being closed. Processes are found by parent, by group and, where /proc exists, by a
# variable in their environment, which also finds detached ones. Missed: a detached process that cleared its environment, and on hosts without /proc any
# fully detached process.
REMOTE_GUARD = r"""
kids() {
  [ -z "$P" ] || ps -A -o pid= -o ppid= -o pgid= -o stat= 2>/dev/null | awk -v r="$P" '$4 !~ /^Z/ {p[$1]=$2; g[$1]=$3}
    END {s[r]=1; do {c=0; for (i in p) if (!(i in s) && (g[i]==r || p[i] in s)) {s[i]=1; c=1}} while (c); for (i in s) if (i in g) print i}'
  grep -l -s -F "TASKRAIL_REMOTE_RUN=$D" /proc/[0-9]*/environ 2>/dev/null | sed 's|^/proc/||; s|/environ$||'; }
stop() { trap '' HUP INT TERM PIPE; exec >/dev/null 2>&1; K=$(kids); n=0  # nobody may be reading any more
  [ -z "$K" ] || kill -s TERM $K 2>/dev/null
  while [ $n -lt 3 ] && [ -n "$(kids)" ]; do sleep 1; n=$((n+1)); done
  n=0; while [ $n -lt 3 ]; do K=$(kids); [ -n "$K" ] || break; kill -s KILL $K 2>/dev/null; n=$((n+1)); done; }
launch() {
  if command -v perl >/dev/null 2>&1; then
    exec perl -e 'use POSIX (); POSIX::setsid(); $SIG{INT} = $SIG{QUIT} = "DEFAULT"; exec {$ARGV[0]} @ARGV; exit 127' -- "$@"
  elif command -v setsid >/dev/null 2>&1; then exec setsid "$@"; else exec "$@"; fi; }
end() { [ -z "$H" ] || kill "$H" 2>/dev/null; stop; exit 143; }
P=; H=; Q=; trap end HUP INT TERM
{ Z=; trap '[ -z "$Z" ] || kill "$Z"; exit' TERM; sleep "$LIMIT" & Z=$!; wait "$Z"; kill -s TERM $$; } 3<&- </dev/null >/dev/null 2>&1 & L=$!
"""


def remote_script(acct, size, limit):
    """POSIX sh run on the remote host: temp dir, scrubbed env, the CLI, cleanup. The first `size` bytes of stdin are the task;
    after that stdin only shows that TaskRail is still there (REMOTE_GUARD). `limit`: seconds after which the host stops by itself."""
    argv = list(acct["cmd"])
    file_mode = any("{task_file}" in a or "{task_dir}" in a for a in argv)
    drop = list(PAID_SWITCHES) + list(acct.get("env_drop", []))
    env_kw = " ".join(f"-u {shlex.quote(k)}" for k in drop if k not in set(acct.get("env_keep", [])))
    env_kw += "".join(f" {shlex.quote(k)}={shlex.quote(str(v))}" for k, v in (acct.get("env_set") or {}).items())
    keep = "|".join(re.escape(k) for k in acct.get("env_keep", []))
    scrub = (f"for v in $(env | sed -n 's/=.*//p' | grep -E -i {shlex.quote(SECRET_ERE)}"
             + (f" | grep -v -x -E {shlex.quote(keep)}" if keep else "") + "); do unset \"$v\"; done")
    run = "launch env " + env_kw + ' "TASKRAIL_REMOTE_RUN=$D" ' + " ".join(_word(a) for a in argv)
    run += " < /dev/null" if file_mode else ' < "$T"'
    n = int(size)
    return ('D=$(mktemp -d) || exit 97; L=; W=; trap \'[ -z "$L$W" ] || kill $L $W 2>/dev/null; rm -rf "$D"\' EXIT; T="$D/task.md"; exec 3<&0; ' + f"LIMIT={int(limit)}" + REMOTE_GUARD
            + f'head -c {n} <&3 > "$T" & H=$!; wait "$H"; H=\n'
            + f'[ "$(wc -c < "$T")" -eq {n} ] && cd "$D" || exit 97\n' + scrub + "\ntrap Q=1 HUP INT TERM\n" + run + " 3<&- & P=$!\ntrap end HUP INT TERM; [ -z \"$Q\" ] || end\n"
            + "{ while read -r _; do :; done; kill -s TERM $$; } <&3 >/dev/null 2>&1 & W=$!\n"
            + 'wait "$P"; R=$?; { kill "$W" "$L"; wait "$W" "$L"; } 2>/dev/null; L=; W=; stop; exit $R')


def ssh_argv(host, remote_cmd):
    exe = boundary.which("ssh")
    if not exe:
        raise OverflowError("ssh not found on PATH (needed for a remote lane)")
    return [exe] + SSH[1:] + [host, remote_cmd]


def remote_run(host, acct, task_text, timeout):
    """Run a lane's CLI on `host`. Its stdin stays open until the command ends: closing it, also by TaskRail being killed, makes
    the host stop the command (see REMOTE_GUARD)."""
    data = task_text.encode("utf-8", "replace")
    argv = ssh_argv(host, "sh -c " + shlex.quote(remote_script(acct, len(data), timeout + 60)))
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         env=boundary.child_env("worker", scrub_secrets=False))
    got = {"out": b"", "err": b""}

    def send():
        with contextlib.suppress(OSError, ValueError):  # the connection may be gone already; the exit code says so
            p.stdin.write(data); p.stdin.flush()

    def collect(k, f):
        with f:
            for chunk in iter(lambda: f.read1(65536), b""):  # kept as it arrives: a pipe held open loses nothing already read
                got[k] += chunk
    threads = [threading.Thread(target=collect, args=(k, f), daemon=True)
               for k, f in (("out", p.stdout), ("err", p.stderr))] + [threading.Thread(target=send, daemon=True)]
    for th in threads:
        th.start()

    def text():
        for th in threads[:2]:
            th.join(10)
        return [got[k].decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n") for k in ("out", "err")]
    try:
        p.wait(timeout)
    except subprocess.TimeoutExpired:
        _hang_up(p, threads[2])
        out, err = text()
        raise subprocess.TimeoutExpired(argv, timeout, output=out, stderr=err) from None
    finally:
        _hang_up(p, threads[2])
    return subprocess.CompletedProcess(argv, p.returncode, *text())


def _hang_up(p, sender, grace=8):
    """Close the connection's input, give the host time to stop the command and answer, then end ssh."""
    if p.poll() is None and sender.is_alive():
        p.kill()  # still sending: closing the pipe would wait for the sender
    sender.join(10)
    with contextlib.suppress(OSError):
        p.stdin.close()
    try:
        p.wait(grace)
    except subprocess.TimeoutExpired:
        p.kill(); p.wait(10)


def remote_probe(host, line, timeout=30):
    """Run a fixed read-only command on the host (exe check, login status, meter). Returns (rc, text)."""
    try:
        p = subprocess.run(ssh_argv(host, line), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=boundary.child_env("worker", scrub_secrets=False))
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
        exe = boundary.which(m["cmd"][0])
        if not exe:
            raise OverflowError(f"account {name}: meter command {m['cmd'][0]!r} not found")
        try:
            p = subprocess.run(boundary.launchable([exe] + list(m["cmd"][1:])), env=env, capture_output=True, text=True, timeout=60,
                               encoding="utf-8", errors="replace")
        except boundary.BatchArgument as ex:
            raise OverflowError(f"account {name}: {ex}") from None
        except (OSError, subprocess.TimeoutExpired) as ex:  # the lane is unavailable now; the router moves on to the next one
            raise OverflowError(f"account {name}: usage meter did not answer ({type(ex).__name__})")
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
        exe = boundary.which(acct["cmd"][0])
        if not exe:
            raise OverflowError(f"account {name}: command {acct['cmd'][0]!r} not found on PATH")
        if not acct.get("allow_paid_wrapper"):
            refuse_paid_wrapper(exe, name)
    if acct.get("meter") and home is not None:
        meter_remaining(acct, name, home)  # respect the provider's own usage limits before dispatching
    return exe


class _Settled(Exception):
    pass


def settle_row(log, row, owned=True):
    """Settle a CLI request exactly once. If a reconcile got there first (it books the same amount), only the tokens are added, as one correction.
    owned=False (reconcile): without the lock nothing is written, the next reconcile does it."""
    def none_yet(kind):
        if any(r.get("id") == row["id"] and r.get("kind") == kind for r in ledger_rows(log)):
            raise _Settled
    try:
        append_line(log, json.dumps(row), precheck=lambda: none_yet("settle"))
    except _Settled:
        if row.get("usage") not in ("unknown", "partial"):
            with contextlib.suppress(_Settled, OverflowError):
                append_line(log, json.dumps({**row, "kind": "correction", "usd": 0.0, "requests": 0}), precheck=lambda: none_yet("correction"))
    except OverflowError:  # the lock could not be had: a spend row is never dropped for that
        if owned:
            append_line(log, json.dumps(row))


def reconcile_cli(log):
    """Settle CLI requests whose TaskRail process has certainly ended (hard kill, crash): in full, marked usage=unknown. Repeatable."""
    rows = ledger_rows(log)
    settled = {r.get("id") for r in rows if r.get("kind") == "settle"}
    for r in rows:
        if r.get("kind") == "reservation" and r.get("id") and r["id"] not in settled and str(r.get("model")).startswith("cli:") and owner_gone(r.get("owner")):
            settle_row(log, {**{k: v for k, v in r.items() if k != "owner"}, "kind": "settle", "usage": "unknown", "exit": 1, "error": "owner ended without settling"}, owned=False)


def run_cli(cfg, name, task_text, root, log, label, home):
    """Run one subscription-CLI request. Returns (exit_code, stdout). Raises OverflowError before
    starting if the account is capped or its CLI is missing."""
    acct = cfg["accounts"][name]
    exe = check_cli(acct, name, log, home)
    if acct.get("file_tools_only_note"):
        task_text = task_text.rstrip() + "\n\n" + str(acct["file_tools_only_note"]) + "\n"
    host = host_of(acct, name)
    zen_summary = None
    if not host:  # local CLI lane: optional Zen hardware advisory (remote hosts and API lanes skip it: local capacity is irrelevant)
        from . import zen as zenmod
        if zenmod.mode() != "off":
            z = zenmod.check(workers=1, workspace=root)
            zen_summary = {k: z.get(k) for k in ("mode", "available", "decision", "workers_fit", "zen_version", "check_ms", "check_cached", "reason")}
            if zenmod.mode() == "enforce" and (not z.get("available") or z.get("decision") != "fit"):
                # before the reservation is written: a deferral spends nothing; routing tries the next lane or stops
                raise OverflowError(f"account {name}: deferred by TASKRAIL_ZEN=enforce ({z.get('reason') if not z.get('available') else 'no hardware headroom now'})")
            if z.get("available") and z.get("decision") == "wait":
                print(f"zen (advisory): no hardware headroom for lane {name} now; running anyway", file=sys.stderr)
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
    if not host:  # before the reservation is written; the task file will be in the temporary folder
        try:
            argv = boundary.without_shim(argv)
            boundary.check_batch_arguments([a.replace("{task_file}", tempfile.gettempdir()).replace("{task_dir}", tempfile.gettempdir()) for a in argv])
        except boundary.BatchArgument as ex:
            raise OverflowError(f"account {name}: {ex}") from None
    rid, now = uuid.uuid4().hex, datetime.datetime.now(datetime.timezone.utc)
    base = {"date": now.date().isoformat(), "ts": now.isoformat(timespec="seconds"), "account": name,
            "model": "cli:" + pathlib.Path(acct["cmd"][0]).stem, "label": label, "id": rid}
    # the reservation is written first and counts as one request even if the process dies or times out
    est = float(acct.get("usd_per_request", 0.0)) if acct.get("paid") else 0.0
    extra = {"billing": "estimate"} if acct.get("paid") else {}
    if zen_summary:
        extra["zen"] = zen_summary
    reconcile_cli(log)
    report = usagefile.Reporter(os.environ.get("TASKRAIL_USAGE_FILE"))
    # the mark stays if the request is cut off or the CLI gives no count: the task then shows the run as unreported or as a lower bound
    self_reporting = not host and (acct.get("usage_format") == "self" or any("usage-wrap" in str(a) or "usage_wrap" in str(a) for a in acct["cmd"]))
    if not self_reporting and os.environ.get(money.LIMIT):  # its cost is known neither before nor after: a dollar limit could not hold
        raise OverflowError(f"cannot price this worker: the task has a dollar limit, and CLI account {name} reports no cost. Wrap its command with taskrail-usage-wrap --model NAME, or use an API account")
    if self_reporting:  # its worker reserves and reports by itself: a second reservation here would block the rest of the run
        before = report.already() if report.path and report.path.exists() else None
        report.begin()
        cash = money.Reporter(os.environ.get("TASKRAIL_USAGE_FILE"))  # it may report tokens only: then its cost is unknown, not 0
        cash_before = cash.already() if cash.path and cash.path.exists() else None
        cash.begin()
        if report.path:
            env[usagefile.CHILD_RESULT] = str(report.path.with_name(f"child-{rid}.txt"))
    else:
        report.admit(int(os.environ.get("TASKRAIL_MAX_TOKENS") or 0) or None)
    env.update(report.child_holds())
    try:
        append_line(log, json.dumps({**base, "kind": "reservation", "in": 0, "cached": 0, "out": 0,
                                     "web_searches": 0, "usd": est, "requests": 1, "owner": owner(), **extra}),
                    precheck=lambda: cap_check(acct, name, log))  # check + reserve are one atomic step
    except BaseException:  # refused: nothing was started
        report.done()
        if self_reporting:
            cash.done()
        raise
    own = usagefile.Reporter(None) if self_reporting else report  # what its wrapper reports is not reported again from its output
    try:  # the task file is created only after the cap check passed, inside the try, so no path leaves it behind
        pools.mark_used(home, name)
        if not host and any("{task_file}" in a for a in argv):
            tmp = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
            tmp.write(task_text); tmp.close()
            argv = [a.replace("{task_file}", tmp.name).replace("{task_dir}", str(pathlib.Path(tmp.name).parent)) for a in argv]
        if host:
            p = remote_run(host, acct, task_text, acct.get("timeout_s", 1800))
        else:
            from .shell import run_tree  # kills the whole tree on timeout (a plain run() would hang on Windows and orphan children on POSIX)
            p = run_tree(argv, input=None if tmp else task_text, cwd=root, env=env, timeout=acct.get("timeout_s", 1800))
    except BaseException as ex:  # timeout, Ctrl-C, SIGTERM, failed start: the request may have been served, so it stays charged in full, as an estimate
        u = None
        if acct.get("usage_format") == "codex" and isinstance(getattr(ex, "output", None), str):
            from . import codexpro
            u = codexpro.usage_from_stdout(ex.output)  # what it reported before it was cut off: a lower bound
        u = u if u and u[0] + u[2] else None
        tin, tcached, tout, twrite = u or (0, 0, 0, 0)
        if u:
            own.report({"tokens": tin + tout, "input": tin, "cached": tcached, "output": tout, "source": "codex", **({"cache_write": twrite} if twrite else {})})
        settle_row(log, {**base, "kind": "settle", "in": tin, "cached": tcached, "out": tout, "web_searches": 0, **({"cache_write": twrite} if twrite else {}),
                         "usd": est, "requests": 1, "exit": 124 if isinstance(ex, subprocess.TimeoutExpired) else 1, "error": type(ex).__name__,
                         **extra, "usage": "partial" if u else "unknown"})
        raise
    finally:
        if tmp:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
    rc, out, err = p.returncode, p.stdout or "", p.stderr or ""
    silent = rc == 0 and not out.strip()  # exit 0 with nothing on stdout is a failed run, never a success
    if silent:
        rc = 70
    text = err + out
    if pools.looks_limited(rc, text):  # checked first: a usage limit must never be recorded as an auth failure
        lim = next((l for l in text.splitlines() if pools.LIMIT_HINT.search(l)), text.strip().splitlines()[-1] if text.strip() else "limit")
        pools.mark_limited(home, name, lim.strip(), until_s=pools.reset_after_s(text))
    elif pools.looks_auth_failure(rc, auth_text := pools.auth_scope(err, out)):  # stderr + the tail of stdout only: a task's own output
        pools.mark_auth_failed(home, name, (_auth_line(auth_text) or "auth failure"))  # that mentions "401" must not park the lane
    elif rc == 0:
        pools.mark_ok(home, name)
    if self_reporting and report.path:
        told = pathlib.Path(env[usagefile.CHILD_RESULT])  # by the wrapper: a changed total would miss a report of 0
        said = told.read_text(encoding="utf-8").split() if told.exists() else []
        told.unlink(missing_ok=True)
        if "nothing" in said:
            report.clear()
            cash.clear()
        else:  # without a report the mark stays: the use of this lane is unknown
            if "tokens" in said or report.path.exists() and report.already() != before:
                report.done()
            if "usd" in said or cash.path.exists() and cash.already() != cash_before:
                cash.done()
    tin = tcached = tout = twrite = 0
    extra = {**extra, "usage": "unknown"}  # zeros without a count are not a measurement
    if acct.get("usage_format") == "codex":  # a --json stream carries real token counts: book them instead of zeros
        from . import codexpro
        u, seen = codexpro.usage_from_stdout(out), codexpro.track_stdout(out)
        whole = seen.complete()
        if seen.impossible and not seen.counted():
            own.reject()
        elif u and (whole or seen.counted()):
            tin, tcached, tout, twrite = u
            own.report({"tokens": tin + tout, "input": tin, "cached": tcached, "output": tout, "source": "codex", **({"cache_write": twrite} if twrite else {})})
            if whole:
                own.done()
            extra = {**extra, "usage": "observed" if whole else "partial", "family": "codex", "native_session": codexpro.thread_id(out)}
    if acct.get("output_format") == "codex_json":
        from . import codexpro
        out = codexpro.final_message(out)
    settle_row(log, {**base, "kind": "settle", "in": tin, "cached": tcached, "out": tout, "web_searches": 0, **({"cache_write": twrite} if twrite else {}),
                     "usd": est, "requests": 1, "exit": rc, **({"silent": True} if silent else {}), **extra})
    if rc != 0 and err:
        print(err[-2000:], file=sys.stderr)
    elif silent:
        print(f"{name}: exit 0 but empty output; treated as failure (exit 70)", file=sys.stderr)
    return rc, out


def _auth_line(text):
    lines = pools.auth_lines(text)
    return lines[0].strip()[:200] if lines else ""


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
                no_own_dollar_limit(a, name)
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


def no_own_dollar_limit(a, name):
    if getattr(a, "max_usd", None) is not None:
        raise OverflowError(f"account {name}: the router's --max-usd holds for API accounts only. Put --max-usd into the account's taskrail-usage-wrap command, or set it on the task")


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
        no_own_dollar_limit(a, name)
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
           "exe": boundary.which(acct["cmd"][0]), "login_dir_env": acct.get("home_env"), "login_dir": str(h) if h else None,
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
