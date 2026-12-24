"""TaskRail router: a small tool-using worker agent on OpenAI or Anthropic models, with hard budgets.

Usage:
  taskrail-router --task task.md [--root .] [--tier cheap|mid] [--account NAME] [--effort low]
                  [--max-turns 30] [--max-tokens N] [--allow src --allow out] [--log run.jsonl]

Configuration lives in one file, $TASKRAIL_HOME/router.json (default ~/.taskrail/router.json; see
taskrail/data/router.example.json). It names the model tiers, prices, accounts (API keys are read from
an environment variable or a key file outside the repo), per-account limits and the spend ledger.

The task file is the whole prompt. The agent gets four tools: list_dir, read_file, write_file, run.
Guards (enforced in code, not by prompt):
  - every file-tool path must resolve inside --root; .secrets/, .git/ and .env files are unreadable
  - write_file only under --allow dirs (default: root)
  - run: no commands mentioning .secrets, codex, curl/wget uploads, rm -rf, git push; 300 s timeout;
    output clipped to 6k chars. This is a denylist, not a sandbox: a command can still reach
    outside --root.
  - per-account limits (daily token cap or paced USD credit); a ledger reservation is written before
    each call and settled after
  - --max-tokens per run (defaults to TASKRAIL_MAX_TOKENS when started by `taskrail run`)
Prompts and file contents are sent to the account's provider (OpenAI by default; set "provider":
"anthropic" on an account to use the Anthropic Messages API, optionally with its own "tiers" and a
"base_url" for an Anthropic-compatible endpoint): never point it at secrets or personal data.
Exit code 0 = finished, 3 = budget/turn cap hit, 1 = error.
"""
import argparse, datetime, hashlib, http.client, json, os, pathlib, re, subprocess, sys, urllib.error, urllib.request, uuid

from . import guarded, money, oai_messages, redact, routerconfig, usagefile
from .shell import find_bash
from .ledgerio import LedgerUnreliable, append_line, check_history, read_ledger, require_reliable  # noqa: F401  (append_line re-exported)

TOOLS = [
    {"type": "function", "name": "list_dir", "description": "List files in a directory (relative to root).",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    {"type": "function", "name": "read_file", "description": "Read a text file (relative to root). Optional line range.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"}}, "required": ["path"]}},
    {"type": "function", "name": "write_file", "description": "Create, overwrite, or (append=true) append to a text file (relative to root). Write large files in parts of at most ~2500 words using append.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}, "append": {"type": "boolean"}}, "required": ["path", "content"]}},
    {"type": "function", "name": "run", "description": "Run a shell command in root (bash on Windows Git Bash). Use for python scripts, tests, builds.",
        "parameters": {"type": "object", "properties": {"cmd": {"type": "string"}}, "required": ["cmd"]}},
]
PLAN_TOOL = {"type": "function", "name": "run_plan",
    "description": "Run several shell commands you already know you need, in order, as ONE plan with no model request between steps. "
                   "plan = {steps:[{id, cmd (literal), effect: 'pure' (changes no file) or 'write', guard (default {return_code:0}; "
                   "also stdout_contains, stdout_not_contains, stdout_equals, stderr_empty), after:[ids], when:{step,outcome:'pass'|'fail'}, "
                   "on_fail:'halt'|'continue', reads:[files your decision depends on], writes:[files it writes], emit:bool}]}. "
                   "The plan stops at the first failed guard and returns receipts. Not for exploration or anything needing approval.",
    "parameters": {"type": "object", "properties": {"plan": {"type": "object"}}, "required": ["plan"]}}
GUARDED_PROMPT = (" When you already know several shell commands you will run in sequence (for example edit, test, lint), or several "
                  "independent read-only checks, submit them as ONE run_plan instead of one tool call per step; use ordinary tools for "
                  "anything uncertain, exploratory, or needing approval.")
# secret-bearing names: .env and its variants (.env.local, .env.production, name.env), key/credential files. A convenience filter
# for the built-in file tool, NOT a sandbox: use OS permissions and a credential-free workspace for untrusted workers.
_BACKUP = r"(\.(bak|old|orig|save|swp|backup|copy|\d+))*~?$"  # an editor's or a careful person's copy of a secret is a secret
_DATA_EXT = r"\.(json|ya?ml|toml|ini|cfg|csv|txt)"  # credentials.py and secrets.py are ordinary source files
DENY_PATH = re.compile(r"(^|[\\/])(\.secrets|\.git|\.ssh|\.aws|\.gnupg|ledger-checkpoints)([\\/]|$)|(^|[\\/])\.env(rc)?([._-][^\\/]*)?~?$|\.env" + _BACKUP +
                       r"|(^|[\\/])(id_(rsa|dsa|ed25519|ecdsa)(_sk)?|auth\.json|[._](netrc|npmrc|pypirc|git-credentials|pgpass)"
                       r"|credentials([_-][\w-]*)?(" + _DATA_EXT + r")?|(client_)?secrets?([_-][\w-]*)?" + _DATA_EXT + ")" + _BACKUP +
                       r"|\.(pem|key|p12|pfx)" + _BACKUP, re.I)
MAX_READ_BYTES = 2_000_000
DENY_CMD = re.compile(r"\.secrets|\bcodex\b|git\s+push|rm\s+-rf\s+[/~]|curl\s+.*(-d|--data|-F|--upload)|wget\s+--post"
                      r"|ledger-checkpoints|\bledgerio\b.*\baccept\b", re.I)  # the owner's decision about the ledger; a denylist, not a boundary
CLIP = 6000
ACCEPT_TIMEOUT_S = 900  # --accept-cmd; the same default as the `tests` verification profile
SYSTEM_PROMPT = ("You are a careful engineering agent working in a local project. Use the tools to inspect, change and "
                 "test files. Prefer small scripts over long manual work. Keep tool output small (head/tail). When done, "
                 "reply with a short final report: what you changed (paths), test results, open problems. Never claim a "
                 "result you did not verify with a tool.")
WEB_SEARCHES_PER_CALL = 5  # the most one model call may make: its fee is reserved before the call
WEB_SEARCH_USD = 0.01  # OpenAI hosted web_search: $10 per 1k calls (search content tokens are billed as input)


def taskrail_home():
    return pathlib.Path(os.environ.get("TASKRAIL_HOME") or pathlib.Path.home() / ".taskrail")


def key_names(agent):
    """Names of the variables that may hold the agent's provider key: never passed to a launched command, whatever they are called."""
    return (getattr(agent, "acct", None) or {}).get("api_key_env"), getattr(agent, "key_var", None)


class Agent:
    def __init__(self, a):
        self.root = pathlib.Path(a.root).resolve()  # work tree: file tools and commands are confined here
        cfg_path = pathlib.Path(getattr(a, "config", None) or taskrail_home() / "router.json").expanduser()
        self.home = cfg_path.parent  # relative paths in the config resolve against its directory
        if not cfg_path.exists():
            raise SystemExit(f"no router config at {cfg_path}; run `taskrail-onboard` to create one from the packaged example, then edit it")
        self.models = routerconfig.load(cfg_path)  # an unknown setting is refused here, before the key is read
        self.max_out = getattr(a, "max_output_tokens", None) or self.models.get("max_output_tokens_per_call", 8000)
        self.account = a.account or self.models.get("default_account") or next(iter(self.models["accounts"]))
        if self.account not in self.models["accounts"]:
            raise SystemExit(f"unknown account {self.account!r}; known: {', '.join(self.models['accounts'])}")
        self.acct = self.models["accounts"][self.account]
        self.log = self._resolve(self.acct.get("spend_log") or self.models.get("spend_log", "spend.jsonl"))
        self.provider = self.acct.get("provider", "openai")
        if self.provider not in ("openai", "anthropic"):
            raise SystemExit(f"account {self.account!r}: unknown provider {self.provider!r} (openai or anthropic)")
        if self.provider == "anthropic" and getattr(a, "web", False):
            raise SystemExit("--web is OpenAI-only; Anthropic accounts have no hosted search in this router")
        self.free = bool(self.acct.get("free"))  # verified-free account (config says so): never blocked by an unreliable ledger
        self.key_var = self.acct.get("key_var") or ("ANTHROPIC_API_KEY" if self.provider == "anthropic" else "OPENAI_API_KEY")
        self.key = self._api_key(self.acct)
        tiers = self.acct.get("tiers") or self.models["tiers"]  # an account may carry its own tier map
        if a.tier not in tiers:
            raise SystemExit(f"account {self.account!r} has no tier {a.tier!r}; known: {', '.join(tiers)}")
        self.model = tiers[a.tier]
        if self.model not in self.models["usd_per_1m"]:
            raise SystemExit(f"no price for model {self.model!r} in usd_per_1m: add it (unpriced models are refused, never counted as free)")
        self.price = self.models["usd_per_1m"][self.model]
        if any(k not in self.price for k in ("in", "cached", "out")):
            raise SystemExit(f"the price of model {self.model!r} in usd_per_1m needs 'in', 'cached' and 'out'; nothing was sent")
        self.effort = a.effort
        self.allow = [(self.root / p).resolve() for p in (a.allow or ["."])]
        self.read_only = bool(getattr(a, "read_only", False))  # routine read-only class: write_file refused (shell is not sandboxed)
        self.runlog = pathlib.Path(a.log) if a.log else None
        self.web = getattr(a, "web", False)  # opt-in OpenAI hosted web_search tool
        self.max_searches = getattr(a, "max_searches", 40)
        self.searches = 0
        # per-task token budget: --max-tokens, else the remaining budget TaskRail passes in TASKRAIL_MAX_TOKENS
        cap = getattr(a, "max_tokens", None) or os.environ.get("TASKRAIL_MAX_TOKENS")
        self.usage_file = os.environ.get("TASKRAIL_USAGE_FILE")
        self.reporter = usagefile.Reporter(self.usage_file)
        self.run_limit = int(os.environ.get("TASKRAIL_MAX_TOKENS") or 0) or None if self.usage_file else None  # shared by all workers of the run
        # an escalation or a second worker of the same run gets what the earlier ones left, not the whole limit again
        spent = getattr(a, "spent", None) or {}
        earlier = max(spent.get("tokens", 0), 0 if getattr(a, "max_tokens", None) else self.reporter.already()) + spent.get("held", 0)
        self.task_cap = max(0, int(cap) - earlier) if cap else None
        self.held = {"tokens": 0}  # reserved size of calls whose usage never arrived: they count against the cap, not as measured use
        self.used = {"tokens": 0, "input": 0, "cached": 0, "output": 0, "calls": 0, "cache_write": 0, "usd": 0.0}
        # dollars: the same three guards (this router's own cap, the run's shared limit, the reservation of the call)
        self.money = money.Reporter(self.usage_file)
        self.billing = "free" if self.free else "api"
        self.run_usd = money.limit()
        own_usd = getattr(a, "max_usd", None)
        cap_usd = money.micro(own_usd) if own_usd is not None else self.run_usd
        self.usd_cap = None if cap_usd is None else max(0, cap_usd - max(spent.get("usd", 0), 0 if own_usd is not None else self.money.already()) - spent.get("held_usd", 0))
        self.held["usd"] = 0  # micro-dollars, like usd_cap
        self.cache_nonce = os.environ.get("TASKRAIL_CACHE_NONCE", "")  # benchmarks: unique per run so runs never share a prompt cache
        self.call_log = []  # one record per model call: what the call was for and how much context it processed
        self.tag = ""
        self.compress_output = bool(getattr(a, "compress_output", False) or os.environ.get("TASKRAIL_COMPRESS_OUTPUT") == "1")
        self.msg_shape = False  # True: call() takes Messages-shaped conversations even on OpenAI accounts
        # label and cache key include the work tree name, so parallel rails that each use a
        # BRIEF.md in their own worktree stay separate in the ledger and in the prompt cache
        self.label = f"{self.root.name}/{a.task}"
        self.guarded = bool(getattr(a, "guarded", False))
        self.evidence_refs = bool(getattr(a, "evidence_refs", False))
        self.tools = TOOLS + ([PLAN_TOOL] if self.guarded else [])
        self.system_text = SYSTEM_PROMPT + (GUARDED_PROMPT if self.guarded else "")
        gdir = pathlib.Path(getattr(a, "guard_dir", None) or os.environ.get("TASKRAIL_GUARD_DIR") or
                            (taskrail_home() / "guarded" / (re.sub(r"[^A-Za-z0-9_-]", "_", self.label)[-40:] + "-" + hashlib.sha256(f"{self.root.resolve()}|{a.task}".encode("utf-8")).hexdigest()[:12])))
        self.certs = gdir / "certificates.jsonl"
        self.gstate = guarded.TaskState(gdir / "state.json")
        self.gpolicy = guarded.Policy(deny=DENY_CMD, path_ok=self._plan_path_ok)
        # one stable cache key per task file so every turn of this task hits the same prompt cache
        self.cache_key = "taskrail-" + re.sub(r"[^A-Za-z0-9_-]", "_", self.label)[-55:]

    # ---- config -------------------------------------------------------------
    def _resolve(self, p):
        q = pathlib.Path(os.path.expanduser(str(p)))
        return q if q.is_absolute() else self.home / q

    def _api_key(self, acct):
        if acct.get("api_key_env"):
            key = os.environ.get(acct["api_key_env"])
            if key:
                return key.strip()
        if acct.get("env_file"):
            for line in self._resolve(acct["env_file"]).read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("export "):
                    line = line[7:].lstrip()
                if line.startswith(self.key_var + "="):
                    return line.split("=", 1)[1].strip().strip("\"'")
        raise SystemExit(f"no API key for account {self.account!r}: set ${acct.get('api_key_env', self.key_var)} "
                         f"or point env_file at a file with {self.key_var}=...")

    # ---- budget -------------------------------------------------------------
    def _read_ledger(self):
        rows, bad = read_ledger(self.log)  # malformed lines are quarantined and the ledger flagged, never skipped silently
        if bad:
            print(f"warning: {len(bad)} malformed record(s) in {self.log}: preserved in .quarantine.jsonl, ledger flagged unreliable",
                  file=sys.stderr)
        return rows

    def rows(self):
        all_rows = self._read_ledger()
        settled_ids = {r.get("id") for r in all_rows if r.get("kind") == "settle" and r.get("id")}
        out = []
        for r in all_rows:
            if r.get("account", "free") != self.account:
                continue
            if r.get("kind") == "reservation" and r.get("id") in settled_ids:
                continue
            out.append(r)
        return out

    def usd(self, inp, cached, out, write=0):
        """inp = total input tokens (including cached reads and cache writes)."""
        cw = self.price.get("cache_write", self.price["in"] * 1.25)
        mult = self.price.get("long_prompt_mult", 1) if inp > self.price.get("long_prompt_over", 10**12) else 1  # e.g. 5x above 100k input tokens
        return mult * ((inp - cached - write) * self.price["in"] + cached * self.price["cached"]
                + write * cw + out * self.price["out"]) / 1e6

    def searches_allowed(self):
        """How many hosted web searches the next call may make."""
        return max(0, min(WEB_SEARCHES_PER_CALL, self.max_searches - self.searches)) if getattr(self, "web", False) else 0

    def worst_usd(self, inp, out):
        """Upper bound for a call before it runs: if this lane can write the whole prompt to a cache, writes cost more than plain input."""
        writes = self.provider != "anthropic" or self.acct.get("prompt_cache", True)  # only there does TaskRail itself decide on caching
        return max(self.usd(inp, 0, out), self.usd(inp, 0, out, write=inp) if writes else 0.0) + self.searches_allowed() * WEB_SEARCH_USD

    def check(self, est_tokens):
        limit = self.acct.get("limit", "none")
        try:
            haircut = require_reliable(self.log, free=self.free, history=False)  # paid calls stop if the ledger has unreviewed malformed records
            if limit != "none":  # the limit is counted from the ledger (also a free account's: above it calls may cost money), so no row may be lost
                haircut = max(haircut, check_history(self.log))
        except LedgerUnreliable as ex:
            raise OverflowError(str(ex))
        today = datetime.datetime.now(datetime.timezone.utc).date()  # ledger rows are dated in UTC
        if limit == "none":
            return
        if limit == "daily_token_cap":
            cap = self.models["daily_token_cap"][self.model]
            used = sum((r.get("in") or 0) + (r.get("out") or 0) for r in self.rows()
                       if r["date"] == today.isoformat() and r["model"] == self.model)
            if used + est_tokens > cap:
                raise OverflowError(f"account {self.account}: daily cap {cap} tokens for {self.model}")
            return
        # limit == "usd": a prepaid credit; with "expires", spend is paced evenly to that date
        a = self.acct
        acct_rows = self.rows()
        spent = sum((r.get("usd") or 0) for r in acct_rows) + haircut  # haircut = owner-accepted bound on unrecorded spend
        spent_today = sum((r.get("usd") or 0) for r in acct_rows if r["date"] == today.isoformat())
        left = a["credit_usd"] - a.get("reserve_usd", 0) - spent
        worst = self.worst_usd(est_tokens - self.max_out, self.max_out)
        if left - worst <= 0:
            raise OverflowError(f"account {self.account}: credit exhausted (spent ${spent:.2f})")
        if a.get("expires"):
            if today.isoformat() > a["expires"]:
                raise OverflowError(f"account {self.account}: credit expired")
            days = (datetime.date.fromisoformat(a["expires"]) - today).days + 1
            daily = (left + spent_today) / days * a.get("pace_multiplier", 1.0)
            if spent_today + worst > daily:
                raise OverflowError(f"account {self.account}: today's pace cap ${daily:.2f} reached (spent today ${spent_today:.2f})")

    def report_usage(self):
        self.reporter.report(self.used)
        self.money.spent(self.used["usd"], self.billing, self.model)

    def _done(self):
        self.reporter.done()
        self.money.done()

    def _lose(self, tokens, micro_usd):
        self.held["tokens"] += tokens
        self.held["usd"] += micro_usd
        self.reporter.lose()
        self.money.lose()

    def append_ledger_row(self, row, precheck=None):
        append_line(self.log, json.dumps(row), precheck=precheck)

    def call(self, input_items, prev=None, est_chars=0):
        est = est_chars // 3 + self.max_out
        if self.task_cap is not None and self.used["tokens"] + self.held["tokens"] + est > self.task_cap:
            raise OverflowError(f"task token budget: {self.used['tokens'] + self.held['tokens']} used, next call needs ~{est}, cap {self.task_cap}")
        worst = money.micro(self.worst_usd(est - self.max_out, self.max_out))
        if self.usd_cap is not None and money.micro(self.used["usd"]) + self.held["usd"] + worst > self.usd_cap:
            raise OverflowError(f"task dollar budget: {money.usd(money.micro(self.used['usd']) + self.held['usd'])} used, next call may cost {money.usd(worst)}, cap {money.usd(self.usd_cap)}")
        self.reporter.admit(self.run_limit, est)
        try:
            self.money.admit(self.run_usd, max(1, worst))
        except BaseException:
            self.reporter.done()
            raise
        rid = uuid.uuid4().hex
        now = datetime.datetime.now(datetime.timezone.utc)
        today = now.date().isoformat()
        base_row = {"date": today, "ts": now.isoformat(timespec="seconds"), "account": self.account,
                    "model": self.model, "label": self.label, "id": rid}
        reserved_in = est - self.max_out
        # the cap check and the reservation are ONE step under the ledger lock: concurrent callers cannot both pass
        try:
            self.append_ledger_row({**base_row, "kind": "reservation", "in": reserved_in, "cached": 0,
                                    "out": self.max_out, "web_searches": 0,
                                    "usd": round(self.worst_usd(reserved_in, self.max_out), 6)},
                                   precheck=lambda: self.check(est))
        except BaseException:  # refused: nothing was sent
            self._done()
            raise
        try:
            if self.provider == "anthropic":
                d, inp, cached, write, out, searches = self._send_anthropic(input_items)
            elif self.msg_shape:  # Messages-shaped conversation (taskrail/bounded.py modes) on an OpenAI account
                sys_text = (f"[session {self.cache_nonce}] " if self.cache_nonce else "") + self.system_text
                d, inp, cached, write, out, searches = self._send_openai(oai_messages.to_input(sys_text, input_items), None)
                d = oai_messages.from_response(d)
            else:
                d, inp, cached, write, out, searches = self._send_openai(input_items, prev)
        except urllib.error.HTTPError as ex:
            # The server answered with an error status (4xx/5xx): treated as unbilled, so the
            # reservation is settled to zero. Timeouts and dropped connections are NOT settled:
            # the request may have run and been billed, so the worst-case reservation keeps counting.
            self.append_ledger_row({**base_row, "kind": "settle", "in": 0, "cached": 0, "out": 0,
                                    "web_searches": 0, "usd": 0.0, "error": f"HTTP {ex.code}"})
            self._done()
            raise
        except BaseException:  # it may have run and been billed; a later call that works must not hide that
            self._lose(est, worst)
            raise
        if inp is None:  # answered without a usable token count: unknown, not 0. The reservation keeps counting, as after a timeout
            self._lose(est, worst)
            self.call_log.append({"tag": self.tag, "input": reserved_in, "cached": 0, "write": 0, "output": 0, "usd": 0.0, "unreported": True})  # `input` is the estimate
            return d
        self.used["tokens"] += inp + out; self.used["input"] += inp; self.used["cached"] += cached
        self.used["output"] += out; self.used["calls"] += 1; self.used["cache_write"] += write
        self.used["usd"] = round(self.used["usd"] + self.usd(inp, cached, out, write) + searches * WEB_SEARCH_USD, 6)
        self.call_log.append({"tag": self.tag, "input": inp, "cached": cached, "write": write, "output": out,
                              "usd": round(self.usd(inp, cached, out, write), 6)})
        self.report_usage()
        self._done()
        self.searches += searches
        row = {**base_row, "kind": "settle", "in": inp, "cached": cached, "out": out, "web_searches": searches,
               "usd": round(self.usd(inp, cached, out, write) + searches * WEB_SEARCH_USD, 6)}
        if write:
            row["cache_write"] = write
        self.append_ledger_row(row)
        return d

    def _send_openai(self, input_items, prev):
        searches = self.searches_allowed()
        tools = self.tools + ([{"type": "web_search"}] if searches else [])
        body = {"model": self.model, "input": input_items, "tools": tools, "prompt_cache_key": self.cache_key,
                "max_output_tokens": self.max_out, "reasoning": {"effort": self.effort}}
        if searches:
            body["max_tool_calls"] = searches  # hosted tools only
        if self.model in self.models.get("cache_24h_models", []):
            body["prompt_cache_retention"] = "24h"
        if prev:
            body["previous_response_id"] = prev
        req = urllib.request.Request("https://api.openai.com/v1/responses", json.dumps(body).encode(),
                                     {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            d = json.load(r)
        u = d.get("usage") or {}
        if not _counts(u):
            return d, None, 0, 0, 0, 0
        inp, out = u["input_tokens"], u["output_tokens"]
        detail = u.get("input_tokens_details") or {}
        cached, write = detail.get("cached_tokens") or 0, detail.get("cache_write_tokens") or 0  # both are parts of input_tokens; writes are billed higher
        searches = sum(1 for o in d.get("output", []) if o.get("type") == "web_search_call")
        return d, inp, cached, write, out, searches

    def _send_anthropic(self, messages):
        """Messages API call. History is resent in full each turn and only ever appended to, so the
        cached prefix stays valid; top-level cache_control moves the breakpoint to the newest block."""
        body = {"model": self.model, "max_tokens": self.max_out, "messages": messages,
                "system": [{"type": "text", "text": (f"[session {self.cache_nonce}] " if self.cache_nonce else "") + self.system_text}],
                "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                          for t in self.tools],
                "output_config": {"effort": {"minimal": "low", "none": "low"}.get(self.effort, self.effort)}}
        if self.acct.get("prompt_cache", True):
            body["cache_control"] = {"type": "ephemeral"}
        url = self.acct.get("base_url", "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        req = urllib.request.Request(url, json.dumps(body).encode(), {
            "x-api-key": self.key, "anthropic-version": self.acct.get("anthropic_version", "2023-06-01"),
            "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            d = json.load(r)
        u = d.get("usage") or {}
        if not _counts(u):
            return d, None, 0, 0, 0, 0
        read = u.get("cache_read_input_tokens") or 0
        write = u.get("cache_creation_input_tokens") or 0
        inp = (u.get("input_tokens") or 0) + read + write  # input_tokens excludes cache reads and writes
        return d, inp, read, write, u.get("output_tokens") or 0, 0

    # ---- tools --------------------------------------------------------------
    def path(self, p, write=False):
        q = (self.root / p).resolve()
        if self.root not in [q, *q.parents]:
            raise PermissionError("outside root")
        if DENY_PATH.search(str(q.relative_to(self.root)).replace("\\", "/")):
            raise PermissionError("denied path")
        if write and getattr(self, "read_only", False):
            raise PermissionError("read-only task: write_file is disabled (task class read_only)")
        if write and not any(al in [q, *q.parents] for al in self.allow):
            raise PermissionError("write not allowed here")
        return q

    def tool(self, name, args):
        try:
            if name == "list_dir":
                q = self.path(args["path"])
                return "\n".join(sorted(x.name + ("/" if x.is_dir() else "") for x in q.iterdir())[:300])
            if name == "read_file":
                q = self.path(args["path"])
                with q.open("rb") as fh:
                    raw = fh.read(MAX_READ_BYTES + 1)  # bounded: a huge file is never read whole just to be clipped
                lines = raw[:MAX_READ_BYTES].decode("utf-8", errors="replace").splitlines()
                if len(raw) > MAX_READ_BYTES:
                    lines.append(f"[truncated: file is larger than {MAX_READ_BYTES} bytes]")
                s, e = args.get("start", 1), args.get("end", len(lines))
                self.gstate.observe(self.root, q.relative_to(self.root).as_posix())
                return guarded.present("\n".join(lines[s - 1:e])[:CLIP * 3], self.gstate, self.evidence_refs)
            if name == "write_file":
                q = self.path(args["path"], write=True)
                q.parent.mkdir(parents=True, exist_ok=True)
                with q.open("a" if args.get("append") else "w", encoding="utf-8") as f:
                    f.write(args["content"])
                self.gstate.observe(self.root, q.relative_to(self.root).as_posix())
                return f"wrote {len(args['content'])} chars"
            if name == "run":
                if DENY_CMD.search(args["cmd"]):
                    return "DENIED by policy"
                rc, so, se = self._exec(args["cmd"], 300)
                out = so + se
                if self.compress_output:  # deterministic compression; the full output stays readable under .taskrail/outputs/
                    from . import compress
                    body, _ = compress.compress(out, limit=CLIP // 2, store=self.root / ".taskrail" / "outputs", label="command output",
                                                pointer_prefix=".taskrail/outputs/")
                    return guarded.present(f"exit {rc}\n" + body, self.gstate, self.evidence_refs)
                return guarded.present(f"exit {rc}\n" + (out[-CLIP:] if len(out) > CLIP else out), self.gstate, self.evidence_refs)
            if name == "run_plan" and self.guarded:
                plan = args.get("plan")
                if isinstance(plan, str):
                    try:
                        plan = json.loads(plan)
                    except ValueError:
                        return "plan rejected: not valid JSON"
                r = guarded.run_plan(plan, root=self.root, exec_fn=self._exec, policy=self.gpolicy, state=self.gstate,
                                     cert_path=self.certs, evidence_refs=self.evidence_refs)
                return r["text"]
            return "unknown tool"
        except Exception as ex:  # tool errors go back to the model, never crash the run
            return f"ERROR {type(ex).__name__}: {ex}"

    def _plan_path_ok(self, p):
        q = (self.root / p).resolve()
        return (q == self.root or self.root in q.parents) and not DENY_PATH.search(p.replace("\\", "/"))

    def _exec(self, cmd, timeout):
        """The ONE command executor, shared by the native run tool and guarded plan steps (parity by construction)."""
        venv = next((v for v in (self.root / ".venv" / "Scripts", self.root / ".venv" / "bin") if v.exists()),
                    self.root / ".venv" / "bin")
        vp = re.sub(r"^([A-Za-z]):", lambda m: "/" + m.group(1).lower(), venv.as_posix())
        from . import boundary
        full = boundary.shell_scrub(key_names(self)) + (f'export PATH="{vp}:$PATH"; ' if venv.exists() else "") + cmd
        bash = find_bash()
        if not bash:
            return 127, "", "no usable bash found (on Windows install Git for Windows or set TASKRAIL_BASH); the WSL launcher is not accepted"
        # The command was chosen by a model, and its output goes back to the provider and into the run log. It gets no
        # provider keys or other secret-named variables (exempt a name with TASKRAIL_ENV_KEEP), never the signing key,
        # and not the hidden acceptance check. On timeout everything it started is stopped; a background process it
        # leaves on a normal exit (a dev server) is allowed to continue. The login shell reads the user's profile, which may
        # set such a variable again: shell_scrub removes it before the command.
        from .shell import run_tree
        base = {k: v for k, v in os.environ.items() if k not in ("BENCH_CHECK_CMD", "BENCH_RUN")}
        try:
            done = run_tree([bash, "-lc", full], cwd=self.root, env=boundary.child_env("tool", base, scrub_names=key_names(self)), timeout=timeout, reap="timeout")
        except subprocess.TimeoutExpired:
            return 124, "", f"timed out after {timeout}s"
        return done.returncode, done.stdout, done.stderr

    def note(self, rec):
        if self.runlog:
            with self.runlog.open("a") as f:
                f.write(json.dumps(rec)[:4000] + "\n")


def _counts(u):
    """Whether the provider's usage record holds both counts and no impossible one. A missing record is not a call that used nothing."""
    count = lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0
    if not isinstance(u, dict) or not (count(u.get("input_tokens")) and count(u.get("output_tokens"))):
        return False
    detail = u.get("input_tokens_details") or {}
    parts = [u.get("cache_read_input_tokens"), u.get("cache_creation_input_tokens"), *([detail.get("cached_tokens"), detail.get("cache_write_tokens")] if isinstance(detail, dict) else [detail])]
    return all(v is None or count(v) for v in parts)


def _text(d):
    return "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")


def run_anthropic(ag, a, task):
    """Tool loop on the Messages API. Assistant content (thinking blocks included) is appended unchanged."""
    msgs = [{"role": "user", "content": task}]
    ctx = len(ag.system_text) + len(task)
    for turn in range(a.max_turns):
        try:
            d = ag.call(msgs, None, ctx)
        except OverflowError as ex:
            print(f"STOPPED: {ex}"); return 3
        msgs.append({"role": "assistant", "content": d.get("content", [])})
        uses = [b for b in d.get("content", []) if b.get("type") == "tool_use"]
        if d.get("stop_reason") == "refusal":
            print(f"REFUSED: {d.get('stop_details') or ''} {_text(d)}"); return 1
        if not uses:
            print(_text(d)); ag.note({"turn": turn, "final": _text(d)}); return 0
        results = []
        for u in uses:
            if d.get("stop_reason") == "max_tokens":  # the last tool call may be cut off
                res = "ERROR: your tool arguments were cut off (too long). Write the file in smaller parts with append=true."
            else:
                res = ag.tool(u["name"], u.get("input") or {})
            ctx += len(res) + len(json.dumps(u.get("input") or {}))
            ag.note({"turn": turn, "tool": u["name"], "args": u.get("input"), "result": res[:500]})
            results.append({"type": "tool_result", "tool_use_id": u["id"], "content": res})
        msgs.append({"role": "user", "content": results})
    msgs[-1]["content"] = list(msgs[-1]["content"]) + [{"type": "text", "text": "Turn limit reached. Give your final report now, no tools."}]
    try:
        print(_text(ag.call(msgs, None, ctx)))
    except OverflowError as ex:
        print(f"STOPPED: {ex}")
    except Exception as ex:
        print(f"STOPPED: turn limit reached; the final report request failed ({type(ex).__name__}: {str(ex)[:200]})")
    return 3


def main():
    started = datetime.datetime.now(datetime.timezone.utc)
    rc = _main()
    if "--resource-footer" in sys.argv or os.environ.get("TASKRAIL_RESOURCE_FOOTER"):  # stderr, opt-in: stdout stays machine-parseable
        try:
            from . import resources
            resources.print_run_footer(sys.stderr, since=started)
        except Exception as ex:  # accounting must never fail the run it reports on
            print(f"resource footer unavailable: {ex}", file=sys.stderr)
    return rc


def _main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".", help="work tree the agent may read, edit (see --allow) and run commands in")
    ap.add_argument("--config", help="router config (default: $TASKRAIL_HOME/router.json, i.e. ~/.taskrail/router.json)")
    ap.add_argument("--task", required=True)
    ap.add_argument("--tier", choices=["cheap", "mid", "nano", "heavy"], help="model tier (default: from the task class, else cheap)")
    ap.add_argument("--account", help="account name from the router config; 'auto' (or omitted, when the config has a 'policy') routes by policy")
    ap.add_argument("--effort", choices=["none", "minimal", "low", "medium", "high"], help="reasoning effort (default: from the task class, else low)")
    ap.add_argument("--task-class", help="basic|standard|intense|auto: priority class from the config's task_classes (see taskrail/taskclass.py)")
    ap.add_argument("--max-turns", type=int, help="turn limit (default: from the task class, else 30)")
    ap.add_argument("--allow", action="append")
    ap.add_argument("--read-only", action="store_true", default=None, help="refuse write_file (set automatically by a task class with read_only)")
    ap.add_argument("--accept-cmd", help="deterministic acceptance check run in --root after the task (exit 0 = accepted)")
    ap.add_argument("--escalate-tier", choices=["cheap", "mid", "heavy"], help="if --accept-cmd fails on a cheaper tier, rerun once on this tier (default: the task class's escalate_tier)")
    ap.add_argument("--log")
    ap.add_argument("--web", action="store_true", help="enable OpenAI hosted web_search (billed per call; OpenAI accounts only)")
    ap.add_argument("--max-searches", type=int, default=40, help="stop offering web_search after this many calls")
    ap.add_argument("--max-tokens", type=int, help="stop before a call that would take this run past N tokens "
                    "(input incl. cached + output); defaults to TASKRAIL_MAX_TOKENS when run under taskrail")
    ap.add_argument("--max-usd", type=money.amount, help="stop before a call that could take this run past N dollars (price table x largest possible "
                    "output of the call; its input is estimated); defaults to TASKRAIL_MAX_USD when run under taskrail")
    ap.add_argument("--guarded", action="store_true", help="offer the run_plan tool: guarded multi-step execution (see taskrail/guarded.py)")
    ap.add_argument("--compress-output", action="store_true", help="compress long command output deterministically (errors, warnings, locations and summaries kept verbatim; full output saved under .taskrail/outputs/)")
    ap.add_argument("--evidence-refs", action="store_true", help="send identical large tool outputs once per task, then as a reference")
    ap.add_argument("--guard-dir", help="where per-task guarded state and certificates live (outside --root)")
    ap.add_argument("--mode", choices=["native", "long", "compact", "bounded", "incremental"], default="native",
                    help="context architecture (see taskrail/bounded.py): native = plain loop; long = prior history preloaded in the prompt; "
                    "compact = long + ordinary compaction; bounded = bounded-context nodes with deterministic retrieval")
    ap.add_argument("--history-dir", help="project history (markdown) for long/compact/bounded modes, relative to --root")
    ap.add_argument("--compact-at", type=int, default=50000, help="compact mode: summarize when a call's input tokens exceed this")
    ap.add_argument("--catalog", action="store_true", help="incremental mode: list every history record (id and title) once in the opening message")
    ap.add_argument("--interrupts", action="store_true", help="incremental mode: deterministic event-triggered interrupt at the finish boundary (taskrail/interrupts.py)")
    ap.add_argument("--supervise", choices=["none", "self", "continuous", "periodic", "event", "adaptive"], help="incremental mode: supervision policy (see taskrail/bounded.py _Supervisor)")
    ap.add_argument("--interrupt-log", help="JSONL outcome log shared across runs (adaptive policy learns thresholds from it)")
    ap.add_argument("--interrupt-priors", help="JSON {label: threshold} learned from an outcome log")
    ap.add_argument("--guarded-nodes", action="store_true", help="bounded mode: offer run_plan only to mechanical (run/verify) nodes")
    ap.add_argument("--stats-file", help="write per-call and per-node accounting JSON here")
    ap.add_argument("--private", action="store_true", help="never route to shared-data accounts (e.g. a free-tier key)")
    ap.add_argument("--resource-footer", action="store_true", help="print the TaskRail resource status footer to stderr when the run ends")
    try:
        a = ap.parse_args()
    except SystemExit:  # nothing was sent
        usagefile.Reporter(os.environ.get("TASKRAIL_USAGE_FILE")).none_used()
        money.Reporter(os.environ.get("TASKRAIL_USAGE_FILE")).none_used()
        raise
    a.max_turns_given = a.max_turns is not None
    a.spent = {"tokens": 0, "held": 0}
    try:
        return _run_and_accept(a)
    except PROVIDER_ERRORS as ex:
        if not hasattr(ex, "provider_problem"):
            raise
        print("ERROR: " + ex.provider_problem, file=sys.stderr)
        return 1
    finally:  # refused before any request: a measured zero. After a request that gave no count its mark is there, and nothing is written
        usagefile.Reporter(os.environ.get("TASKRAIL_USAGE_FILE")).none_used()
        money.Reporter(os.environ.get("TASKRAIL_USAGE_FILE")).none_used()


def _run_and_accept(a):
    rc = _dispatch(a)
    if not a.accept_cmd:
        return rc
    ok = _accept(a)
    esc = a.escalate_tier or getattr(a, "class_escalate", None)
    order = ["nano", "cheap", "mid", "heavy"]
    if not ok and esc and order.index(esc) > order.index(a.tier or "cheap"):
        print(f"acceptance: FAILED on tier {a.tier}; escalating once to {esc}", file=sys.stderr)
        a.tier, a.read_only = esc, a.read_only
        rc = _dispatch(a, reclassify=False)
        ok = _accept(a)
    print(f"acceptance: {'PASSED' if ok else 'FAILED'} (tier {a.tier})", file=sys.stderr)
    return rc if ok else (rc or 4)


def _accept(a):
    import subprocess
    from .shell import run_check
    try:
        r, _sh = run_check(a.accept_cmd, cwd=a.root, timeout=ACCEPT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        print(f"acceptance: the command did not finish in {ACCEPT_TIMEOUT_S}s", file=sys.stderr)
        return False
    return r.returncode == 0


def _dispatch(a, reclassify=True):
    if not pathlib.Path(a.task).is_file():  # --task is a FILE; a sentence here used to end in a traceback
        print(f"taskrail-router: error: --task must be a path to a task file (got {a.task[:60]!r}); write the task text to a file first", file=sys.stderr)
        raise SystemExit(2)
    cfg_path = pathlib.Path(a.config or taskrail_home() / "router.json").expanduser()
    from . import taskclass
    cfg = routerconfig.load(cfg_path) if cfg_path.exists() else {}  # refuses unknown settings of any account before one is chosen
    if reclassify:
        a.class_decision = taskclass.apply(a, cfg,
                                           pathlib.Path(a.task).read_text(encoding="utf-8", errors="replace"))
    if reclassify and a.class_decision["task_class"]:
        print(f"task class: {a.class_decision['task_class']} ({a.class_decision['reason']}) -> {a.class_decision['applied']}", file=sys.stderr)
    if a.account in (None, "auto") and cfg_path.exists():
        if cfg.get("policy"):
            from . import routing
            a.account = None
            return routing.route_and_run(a, cfg, cfg_path, run_api, Agent)
    if a.account and cfg_path.exists():
        if (cfg.get("accounts", {}).get(a.account) or {}).get("kind") == "cli":
            from . import routing
            return routing.run_explicit(a, cfg, cfg_path, a.account)
    if a.account == "auto":
        a.account = None
    return run_api(Agent(a), a)


PROVIDER_ERRORS = (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError, json.JSONDecodeError)


def provider_problem(ag, ex):
    """One sentence for a failed request: what happened and what to do. Never the key, and never the provider's text about a key."""
    acct, where = ag.acct, routerconfig.address(ag.acct)
    who = f"account {ag.account!r}"
    if isinstance(ex, urllib.error.HTTPError):
        code, said = ex.code, ""  # the provider's own text only when it is not about keys: it may quote a part of one
        if code not in (401, 403):
            try:
                body = json.loads(ex.read(20000).decode("utf-8", errors="replace"))
                said = " ".join(str((body.get("error") or {}).get("message") or "").split())
            except Exception:  # no readable reason: the status alone must do
                said = ""
            low, key = said.lower(), (ag.key or "").lower()
            if re.search(r"\bkeys?\b|api.?key|auth|credential|bearer|secret", low) or any(key[i:i + 5] in low for i in range(max(0, len(key) - 4))):
                said = ""
            said = redact.redact_text(said, identity=False)[:200]
        said = f" It said: {said}" if said else ""
        if code in (401, 403):
            source = " or ".join(filter(None, (acct.get("api_key_env") and f"the variable {acct['api_key_env']}", acct.get("env_file") and f"{ag.key_var} in {acct['env_file']}")))
            what = "refused the key" if code == 401 else "does not allow this request with the key"
            return f"{where} {what} of {who} (HTTP {code}). Check {source}" + (" and that the key belongs to this provider." if code == 401 else f" and that the key may use model {ag.model}.")
        if code == 404:
            return f"{where} does not know this address or model {ag.model} (HTTP 404, {who}). Check \"tiers\"" + (" and \"base_url\"" if ag.provider == "anthropic" else "") + f" in router.json.{said}"
        if code == 429:
            return f"{where} refused the request of {who}: rate limit reached or no credit left (HTTP 429). Wait, or check the plan and credit there.{said}"
        if code >= 500:
            return f"{where} has a problem of its own (HTTP {code}, {who}). Repeat the run in a while.{said}"
        return f"{where} refused the request of {who} (HTTP {code}). Check the model {ag.model} and the settings in router.json.{said}"
    if isinstance(ex, json.JSONDecodeError):
        return f"{where} did not answer like a model provider ({who}). Check the address in router.json."
    reason = getattr(ex, "reason", None) or ex
    if isinstance(reason, TimeoutError):
        return f"{where} did not answer in time ({who}). The request may have been billed, so its reservation stays in the ledger. Repeat the run in a while."
    return f"{where} could not be reached, or the connection broke ({who}, {type(reason).__name__}). Check the network and the address; the reservation of this request stays in the ledger."


def run_api(ag, a):
    try:
        return _run_api(ag, a)
    except PROVIDER_ERRORS as ex:  # goes on up: a failed request ends the whole run, no check and no dearer tier follows
        ex.provider_problem = provider_problem(ag, ex)
        raise
    finally:
        if isinstance(getattr(a, "spent", None), dict):
            a.spent["tokens"] += ag.used["tokens"]
            a.spent["held"] += ag.held["tokens"]
            a.spent["usd"] = a.spent.get("usd", 0) + money.micro(ag.used["usd"])
            a.spent["held_usd"] = a.spent.get("held_usd", 0) + ag.held["usd"]


def _run_api(ag, a):
    sysmsg = SYSTEM_PROMPT
    task = pathlib.Path(a.task).read_text(encoding="utf-8")
    if getattr(a, "mode", "native") != "native":  # context architectures run on either provider, one code path
        from . import bounded
        ag.msg_shape = ag.provider == "openai"
        return bounded.run(ag, a, task)
    if ag.provider == "anthropic":
        return run_anthropic(ag, a, task)
    items = [{"role": "system", "content": sysmsg}, {"role": "user", "content": task}]
    prev, ctx = None, len(sysmsg) + len(task)
    for turn in range(a.max_turns):
        try:
            d = ag.call(items, prev, ctx)
        except OverflowError as ex:
            print(f"STOPPED: {ex}"); return 3
        prev = d["id"]
        calls = [o for o in d.get("output", []) if o.get("type") == "function_call"]
        text = "".join(c.get("text", "") for o in d.get("output", []) if o.get("type") == "message"
                       for c in o.get("content", []))
        if not calls:
            print(text); ag.note({"turn": turn, "final": text}); return 0
        items = []
        for c in calls:
            try:
                args = json.loads(c.get("arguments") or "{}")
                res = ag.tool(c["name"], args)
            except json.JSONDecodeError:
                args, res = {}, "ERROR: your tool arguments were cut off (too long). Write the file in smaller parts with append=true."
            ctx += len(res) + len(c.get("arguments") or "")
            ag.note({"turn": turn, "tool": c["name"], "args": args, "result": res[:500]})
            items.append({"type": "function_call_output", "call_id": c["call_id"], "output": res})
    # The Responses API rejects a follow-up that leaves the last turn's function calls unanswered, so the pending
    # function_call_output items are sent together with the final-report request (issue #4 item 6).
    try:
        d = ag.call(items + [{"role": "user", "content": "Turn limit reached. Give your final report now, no tools."}], prev, ctx)
        print("".join(c.get("text", "") for o in d.get("output", []) if o.get("type") == "message" for c in o.get("content", [])))
    except OverflowError as ex:
        print(f"STOPPED: {ex}")
    except Exception as ex:  # the work is done and booked per call; a failed summary request must not crash the run
        print(f"STOPPED: turn limit reached; the final report request failed ({type(ex).__name__}: {str(ex)[:200]})")
    return 3


if __name__ == "__main__":
    sys.exit(main())
