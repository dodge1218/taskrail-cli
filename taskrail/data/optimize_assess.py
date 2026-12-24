#!/usr/bin/env python3
"""TaskRail Optimize: local, read-only, deterministic AI-workflow cost assessment. Python 3.9+ standard library only.

Reads usage METADATA (token counts, model names, timestamps, tool names, tool-output sizes) from agent runtime logs and
receipts. It never stores or prints message content, prompts, tool inputs (only hashes) or credentials, never opens credential
files, never contacts the network, and changes nothing. TaskRail does not need to be installed.

Sources (each optional; a missing source is reported as "unavailable", never as zero):
  --claude-dir   Claude Code transcripts (default ~/.claude/projects)        assistant usage incl. 5m/1h cache writes
  --codex-dir    Codex CLI rollouts (default ~/.codex/sessions)              token_count events
  --openclaw-dir OpenClaw sessions (default ~/.openclaw/agents)              message usage
  --ledger       TaskRail router spend ledger(s) (JSONL settle rows)         TaskRail-managed workers, review calls
  --external     external API receipts (JSONL or CSV: ts, provider, kind, cost_usd, status, request_hash|request)
  --comparison   paired with/without results (JSONL: arm, success, usd|cost_usd)  for a VERIFIED native-vs-TaskRail finding
Discovery of the default locations happens only with --discover; otherwise pass paths explicitly.

usage: python assess.py --discover [--period 7d] [--out report.md] [--receipt baseline.json] [--omit external,...]
"""
from __future__ import annotations

import argparse, csv, datetime as dt, glob, hashlib, io, json, os, pathlib, re, sys, time

try:
    from taskrail import redact  # the package's one redaction; `taskrail optimize` always provides it
except ImportError:
    redact = None

VERSION = "0.3"  # 0.3: MCP tool names of Codex hashed before caching too (old cache entries are ignored)
RAW = False  # --raw: names as recorded
# MODELED list prices, USD per 1M tokens (in, cache read, output). Cache writes: Anthropic-style 5m = 1.25 x in, 1h = 2 x in;
# OpenAI-style writes are billed as ordinary input. Unknown models stay unpriced (never counted as free). Override: --prices.
PRICES = {
    "claude-fable-5-2": (8.0, 0.20, 40.0), "claude-fable-5": (10.0, 1.0, 50.0), "claude-mythos": (8.0, 0.20, 40.0),
    "claude-opus-5-5": (4.0, 0.20, 20.0), "claude-opus-5": (5.0, 0.50, 25.0), "claude-opus-4": (5.0, 0.50, 25.0),
    "claude-sonnet-5-5": (2.0, 0.10, 10.0), "claude-sonnet-5": (2.0, 0.20, 10.0), "claude-sonnet-4": (3.0, 0.30, 15.0),
    "claude-haiku-5-5": (0.10, 0.01, 0.50), "claude-haiku-4": (1.0, 0.10, 5.0),
    "gpt-5.4-nano": (0.20, 0.02, 1.25), "gpt-5.4-mini": (0.75, 0.075, 4.5), "gpt-5.4": (2.5, 0.25, 15.0),
}
PREMIUM = ("claude-fable", "claude-mythos", "claude-opus", "gpt-5.4-pro")
POLL_TOOLS = {"taskoutput", "bashoutput", "taskget", "taskcheck", "mcptaskcheck", "sleep", "wait", "poll", "status"}
SUBAGENT_TOOLS = {"task", "agent"}
COMMON_NAMES = {"bash", "powershell", "shell", "execcommand", "applypatch", "read", "edit", "write", "glob", "grep", "webfetch", "websearch", "todowrite",
                "native", "taskrail", "baseline", "(unnamed)"}
STATUS = ("OBSERVED", "ESTIMATED", "HYPOTHESIZED", "VERIFIED")

# What TaskRail (or a native setting) can do about each opportunity, and how strong our own evidence is. Keep honest.
CAPABILITIES = {
    "bounded_workers": ("TaskRail bounded-context workers (`taskrail-router --mode bounded`)", "VALIDATED on our synthetic benchmark only: "
                        "latest repeat, 60 pairs: 38% lower list USD per run, but 43 against 50 of 60 passed (docs/SCOREBOARD.md). Not yet measured on your workload."),
    "deterministic_checks": ("Executable acceptance checks instead of AI review (TaskRail proof gates / your test suite)",
                             "VALIDATED on our benchmark: AI review arms cost +23% to +59% more per run with no success gain (experiment 4)."),
    "task_classes": ("TaskRail task priority classes (`task_classes` in router config; `--task-class basic`)", "MEASURED no saving so far: basic vs standard profile on 6 small tasks, 48 pairs, -0% USD, success 48/48 vs 47/48 (gpt-5.4-mini). Untested on reasoning-heavy routine work."),
    "cache_ttl": ("Provider cache-retention setting (runtime or API option; not controlled by TaskRail)", "EXTERNAL: depends on your runtime exposing it."),
    "partition": ("Separate sessions per project with a shared reference file (native practice, no TaskRail needed)", "NATIVE practice; savings must be measured."),
    "tool_compression": ("Tool-output compression with recoverable full logs", "NOT IN TASKRAIL CORE: use an external tool (e.g. RTK, Apache-2.0) or head/tail discipline."),
    "event_completion": ("Event-driven completion instead of polling (background-task notifications)", "NATIVE in most runtimes; no TaskRail feature needed."),
    "external_dedup": ("Request deduplication / retry limits for external APIs", "UNSUPPORTED in TaskRail: no adapter. Manual practice or your own wrapper."),
    "native": ("Keep native execution", "Recommended when the evidence says native is cheaper per verified outcome."),
}


# ----------------------------------------------------------------------------- helpers
def h(s):
    return hashlib.sha256(str(s).encode("utf-8", "replace")).hexdigest()[:10]


def tool_name(n):
    """Built-in tool names are kept (needed for polling and subagent detection); MCP tool names reveal which services a user
    has connected, so they are reduced to 'mcp:<hash>' before anything is stored, cached or reported."""
    n = str(n or "")
    return "mcp:" + h(n) if n.lower().startswith("mcp") and n.lower().replace("_", "") not in POLL_TOOLS else n


def shown(name):
    """A name taken from a log or an input file, for the report. A name that is not well known is shown as a hash, because it
    could hold anything (a project or customer name matches no secret pattern)."""
    s = str(name)
    if RAW:
        return s
    known = s.lower().replace("_", "") in POLL_TOOLS | SUBAGENT_TOOLS | COMMON_NAMES or re.fullmatch(r"mcp:[0-9a-f]{10}", s)
    listed = any(re.fullmatch(re.escape(k) + r"(?:-\d{8})?", s) for k in PRICES)
    return s if known or listed or not s else "name-" + h(s)


def ts_of(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e12 else float(v)
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def price(model, table):
    m = (model or "").lower()
    best = max((k for k in table if m.startswith(k) or k in m), key=len, default=None)
    return table.get(best) if best else None


def period_bounds(spec, now=None):
    now = now or time.time()
    if spec in (None, "", "all"):
        return 0.0, now, "all available records"
    if spec == "session":
        return None, now, "most recent session"
    if ":" in spec:
        a, b = spec.split(":", 1)
        return ts_of(a + "T00:00:00+00:00"), ts_of(b + "T23:59:59+00:00"), spec
    unit = {"h": 3600, "d": 86400}[spec[-1]]
    return now - float(spec[:-1]) * unit, now, f"previous {spec}"


class Reader:
    """Counts what the assessment itself reads (its own overhead), and caches parsed files by path, size and mtime."""
    def __init__(self, cache_dir):
        self.files = self.bytes = self.cached_files = 0
        self.cache_dir = pathlib.Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    def parse(self, path, fn):
        st = os.stat(path)
        key = h(f"{path}|{st.st_size}|{st.st_mtime_ns}|{fn.__name__}|{VERSION}")
        cf = self.cache_dir / f"{key}.json" if self.cache_dir else None
        if cf and cf.exists():
            self.cached_files += 1
            return json.loads(cf.read_text(encoding="utf-8"))
        self.files += 1
        self.bytes += st.st_size
        recs = fn(path)
        if cf:
            cf.write_text(json.dumps(recs), encoding="utf-8")
        return recs


def call(**kw):
    base = dict(src="", runtime="", session="", role="parent", model="", ts=None, fresh=0, read=0, w5=0, w1h=0, wother=0, out=0,
                reasoning=0, cost=None, cwd="", tools=[], results=[], subagents=0)
    base.update(kw)
    return base


# ----------------------------------------------------------------------------- parsers (metadata only)
def parse_claude_file(path):
    sub = "subagents" in pathlib.Path(path).parts
    recs, by_id, tool_names = [], {}, {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"usage"' not in line and '"tool_result"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get("message") if isinstance(d.get("message"), dict) else {}
            if d.get("type") == "assistant" and m.get("usage"):
                u, mid = m["usage"], m.get("id") or d.get("uuid")
                cc = u.get("cache_creation") or {}
                w1h, w5 = cc.get("ephemeral_1h_input_tokens") or 0, cc.get("ephemeral_5m_input_tokens") or 0
                wtot = u.get("cache_creation_input_tokens") or 0
                tools = []
                for b in m.get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        tool_names[b.get("id")] = tool_name(b.get("name", ""))
                        tools.append([tool_name(b.get("name", "")), h(json.dumps(b.get("input"), sort_keys=True))])
                r = call(src="claude", runtime="Claude Code", session=h(d.get("sessionId") or path), model=m.get("model", ""),
                         role="unmanaged_worker" if (sub or d.get("isSidechain")) else "parent", ts=ts_of(d.get("timestamp")),
                         fresh=u.get("input_tokens") or 0, read=u.get("cache_read_input_tokens") or 0, w5=w5, w1h=w1h,
                         wother=max(0, wtot - w5 - w1h), out=u.get("output_tokens") or 0, cwd=h(d.get("cwd", "")), tools=tools,
                         subagents=sum(1 for t in tools if t[0].lower() in SUBAGENT_TOOLS))
                if mid in by_id:  # one API response is logged once per content block: keep one record, merge tool uses
                    prev = by_id[mid]
                    prev["tools"] += [t for t in tools if t not in prev["tools"]]
                    prev["subagents"] = sum(1 for t in prev["tools"] if t[0].lower() in SUBAGENT_TOOLS)
                    prev["out"] = max(prev["out"], r["out"])
                else:
                    by_id[mid] = r
                    recs.append(r)
            elif d.get("type") == "user" and isinstance(m.get("content"), list) and recs:
                for b in m["content"]:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        c = b.get("content")
                        size = len(c) if isinstance(c, str) else sum(len(x.get("text", "")) for x in c or [] if isinstance(x, dict))
                        recs[-1]["results"].append([tool_names.get(b.get("tool_use_id"), ""), size])
    return recs


def parse_codex_file(path):
    recs, model, last_total, role, pending = [], "", None, "parent", []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
            t = d.get("type")
            if t == "session_meta":
                src = str(p.get("source") or p.get("originator") or "").lower()
                role = "unmanaged_worker" if "exec" in src else "parent"
            elif t == "turn_context":
                model = p.get("model") or model
            elif t == "response_item" and p.get("type") in ("function_call", "custom_tool_call"):
                pending.append([tool_name(p.get("name", "")), h(p.get("arguments") or p.get("input") or "")])
            elif t == "response_item" and p.get("type") in ("function_call_output", "custom_tool_call_output") and recs:
                out = p.get("output")
                recs[-1]["results"].append(["", len(out) if isinstance(out, str) else len(json.dumps(out or ""))])
            elif t == "event_msg" and p.get("type") == "token_count" and p.get("info"):
                info = p["info"]
                tot = (info.get("total_token_usage") or {}).get("total_tokens")
                if tot is not None and tot == last_total:
                    continue  # repeated report of the same call
                last_total = tot
                u = info.get("last_token_usage") or {}
                cached = u.get("cached_input_tokens") or 0
                w = u.get("cache_write_input_tokens") or 0
                recs.append(call(src="codex", runtime="Codex", session=h(path), role=role, model=model, ts=ts_of(d.get("timestamp")),
                                 fresh=max(0, (u.get("input_tokens") or 0) - cached - w), read=cached, wother=w,
                                 out=u.get("output_tokens") or 0, reasoning=u.get("reasoning_output_tokens") or 0, tools=pending))
                pending = []
    return recs


def parse_openclaw_file(path):
    recs = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"usage"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get("message") if isinstance(d.get("message"), dict) else {}
            u = m.get("usage") or {}
            if not u or not any(u.get(k) for k in ("input", "output", "cacheRead", "cacheWrite")):
                continue
            recs.append(call(src="openclaw", runtime="OpenClaw", session=h(path), model=m.get("model", ""), ts=ts_of(d.get("timestamp")),
                             fresh=u.get("input") or 0, read=u.get("cacheRead") or 0, wother=u.get("cacheWrite") or 0,
                             out=u.get("output") or 0, cost=(u.get("cost") or {}).get("total")))
    return recs


def parse_ledger_file(path):
    recs = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("kind") != "settle" or r.get("error") or not ((r.get("in") or 0) + (r.get("out") or 0)):
                continue
            w = r.get("cache_write") or 0
            label = str(r.get("label", "")) + " " + str(r.get("tag", ""))
            recs.append(call(src="taskrail", runtime="TaskRail router", session=h(r.get("label", "")), model=r.get("model", ""),
                             role="review" if ("rev." in label or "review" in label.lower()) else "managed_worker", ts=ts_of(r.get("ts")),
                             fresh=max(0, (r.get("in") or 0) - (r.get("cached") or 0) - w), read=r.get("cached") or 0, wother=w,
                             out=r.get("out") or 0, cost=r.get("usd")))
    return recs


def parse_external(path):
    txt = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
    if pathlib.Path(path).suffix.lower() == ".csv":
        rows = list(csv.DictReader(io.StringIO(txt)))
    else:
        rows = [json.loads(l) for l in txt.splitlines() if l.strip()]
    out = []
    for r in rows:
        key = r.get("request_hash") or (h(r["request"]) if r.get("request") else None)
        cost = r.get("cost_usd")
        out.append(dict(ts=ts_of(r.get("ts")), provider=str(r.get("provider", "?")), kind=str(r.get("kind", "?")).lower(), key=key,
                        cost=float(cost) if cost not in (None, "") else None, status=str(r.get("status", "ok")).lower(),
                        intentional_variant=str(r.get("intentional_variant", "")).lower() in ("1", "true", "yes")))
    return out


# ----------------------------------------------------------------------------- accounting
def usd(r, table):
    """MODELED list-price USD for one call, or None when the model has no price (never zero)."""
    p = price(r["model"], table)
    if not p:
        return None
    pin, pread, pout = p
    anth = r["src"] in ("claude",) or (r["model"] or "").startswith("claude")
    w = r["w5"] * 1.25 * pin + r["w1h"] * 2.0 * pin + r["wother"] * (1.25 if anth else 1.0) * pin
    return (r["fresh"] * pin + r["read"] * pread + w + r["out"] * pout) / 1e6


def parts(r, table):
    p = price(r["model"], table)
    if not p:
        return None
    pin, pread, pout = p
    anth = r["src"] == "claude" or (r["model"] or "").startswith("claude")
    return dict(fresh=r["fresh"] * pin / 1e6, read=r["read"] * pread / 1e6,
                write=(r["w5"] * 1.25 * pin + r["w1h"] * 2.0 * pin + r["wother"] * (1.25 if anth else 1.0) * pin) / 1e6, out=r["out"] * pout / 1e6)


def sessions_of(calls):
    by = {}
    for r in calls:
        by.setdefault((r["src"], r["session"]), []).append(r)
    for v in by.values():
        v.sort(key=lambda r: r["ts"] or 0)
    return by


def ctx(r):
    return r["fresh"] + r["read"] + r["w5"] + r["w1h"] + r["wother"]


# ----------------------------------------------------------------------------- detectors
def opp(key, title, status, evidence, current, addressable, intervention, cap, experiment, confidence, effort, quality_risk, security_risk="none",
        savings=None, dependencies="none", overlaps=()):
    return dict(key=key, title=title, status=status, evidence=evidence, current_usd=current, addressable_usd=addressable, savings_usd=savings,
                intervention=intervention, capability=cap, experiment=experiment, confidence=confidence, effort=effort,
                quality_risk=quality_risk, security_risk=security_risk, dependencies=dependencies, overlaps=list(overlaps))


def cache_econ(calls, table):
    """Cache economics from the request timeline: hit share, write share of cost, idle-gap rebuilds, and a replay of your own
    request intervals under 5-minute vs 1-hour retention (ESTIMATED; Anthropic-style write prices 1.25x / 2x input)."""
    ses = sessions_of(calls)
    sav_1h = sav_5m = 0.0
    n_rebuild = 0
    for (src, _), seq in ses.items():
        for prev, cur in zip(seq, seq[1:]):
            p = price(cur["model"], table)
            if not p or prev["ts"] is None or cur["ts"] is None:
                continue
            pin, pread = p[0], p[1]
            gap = cur["ts"] - prev["ts"]
            wr = cur["w5"] + cur["w1h"] + cur["wother"]
            rebuilt = wr >= 0.5 * max(1, ctx(prev)) and ctx(prev) > 2000
            if cur["w5"] and rebuilt and 300 < gap <= 3600:  # 5m entry expired; a 1h entry would still have been readable
                n_rebuild += 1
                sav_1h += wr * (1.25 * pin - pread) / 1e6
            if cur["w1h"] and cur["read"] and 300 < gap <= 3600:  # this read relied on 1h retention
                sav_5m -= cur["read"] * (1.25 * pin - pread) / 1e6
        for r in seq:
            p = price(r["model"], table)
            if p:
                sav_1h -= r["w5"] * (2.0 - 1.25) * p[0] / 1e6
                sav_5m += r["w1h"] * (2.0 - 1.25) * p[0] / 1e6
    priced = [r for r in calls if usd(r, table) is not None]
    pp = [parts(r, table) for r in priced]
    tot = sum(sum(x.values()) for x in pp) or 1e-9
    proc = sum(ctx(r) for r in calls) or 1
    gaps = [b["ts"] - a["ts"] for seq in ses.values() for a, b in zip(seq, seq[1:]) if a["ts"] and b["ts"]]
    return dict(hit_share=sum(r["read"] for r in calls) / proc, write_share_usd=sum(x["write"] for x in pp) / tot,
                read_share_usd=sum(x["read"] for x in pp) / tot, writes_5m=sum(r["w5"] for r in calls), writes_1h=sum(r["w1h"] for r in calls),
                writes_other=sum(r["wother"] for r in calls), rebuilds=n_rebuild, ttl_1h_delta_usd=sav_1h, ttl_5m_delta_usd=sav_5m,
                gaps_5_60min=sum(1 for g in gaps if 300 < g <= 3600), gaps_over_1h=sum(1 for g in gaps if g > 3600), calls=len(calls))


def restart_estimate(seq, table, threshold, handoff=20_000):
    """ESTIMATED saving if the session had restarted with a `handoff`-token summary whenever context passed `threshold`.
    Assumes the same calls, the same context growth after each restart, the restart prefix written once at the 1h write price
    and then read from cache. Cache reuse inside each phase is kept. Returns (saving_usd, restarts)."""
    saved, restarts, offset = 0.0, 0, 0
    for prev, cur in zip([None] + seq[:-1], seq):
        p = price(cur["model"], table)
        if not p:
            continue
        c = ctx(cur)
        if prev is not None and c < 0.6 * ctx(prev):
            offset = 0  # the real session compacted or reset here
        if c - offset > threshold:
            restarts += 1
            offset = max(0, c - handoff)
            saved -= handoff * 2.0 * p[0] / 1e6  # writing the handoff prefix
        cut = min(offset, c)
        saved += cut * p[1] / 1e6  # tokens no longer re-read from cache on this call
    return saved, restarts


def detect(calls, ext, comp, table, total_usd):
    ops = []
    ses = sessions_of(calls)
    priced = [r for r in calls if usd(r, table) is not None]
    ce = cache_econ(calls, table)
    sav_1h, sav_5m, n_rebuild = ce["ttl_1h_delta_usd"], ce["ttl_5m_delta_usd"], ce["rebuilds"]
    writes_usd = sum(parts(r, table)["write"] for r in priced)
    if writes_usd > 0:
        best = max(sav_1h, sav_5m)
        if best >= max(1.0, 0.02 * total_usd):  # material: at least $1 and 2% of spend
            which = "1-hour" if sav_1h >= sav_5m else "5-minute"
            ops.append(opp("cache_ttl", f"Cache retention: {which} entries would have cost less", "ESTIMATED",
                           f"cache writes ${writes_usd:,.2f} of ${total_usd:,.2f}; {n_rebuild} prefix rebuilds after a 5-60 min idle gap; replaying your own request "
                           f"intervals: 1h retention {sav_1h:+,.2f} USD, 5m retention {sav_5m:+,.2f} USD vs what you paid (assumes same calls, Anthropic write prices 1.25x/2x).",
                           writes_usd, abs(best), f"Use {which} cache retention where your runtime exposes it.", "cache_ttl",
                           f"one week with {which} retention on the same kind of work; compare cache-write and cache-read USD per session", "medium", "low",
                           "none", savings=best, dependencies="runtime must expose the cache retention setting"))
    # --- long, growing, multi-project sessions
    heavy = []
    for (src, sid), seq in ses.items():
        if len(seq) < 20:
            continue
        cs = [ctx(r) for r in seq]
        dur = ((seq[-1]["ts"] or 0) - (seq[0]["ts"] or 0)) / 3600
        cwds = len({r["cwd"] for r in seq if r["cwd"]})
        read_usd = sum((parts(r, table) or {}).get("read", 0) for r in seq)
        sess_usd = sum(usd(r, table) or 0 for r in seq)
        if max(cs) > 150_000 and (dur > 8 or cwds >= 3):
            heavy.append((sess_usd, read_usd, max(cs), dur, cwds, len(seq), seq))
    if heavy:
        heavy.sort(key=lambda x: -x[0])
        s_usd, r_usd = sum(x[0] for x in heavy), sum(x[1] for x in heavy)
        top = heavy[0]
        est = {t: [sum(v) for v in zip(*[restart_estimate(x[6], table, t) for x in heavy])] for t in (100_000, 150_000, 200_000)}
        best_t = max(est, key=lambda t: est[t][0])
        restart_txt = "; ".join(f"restart at {t // 1000}k: {est[t][0]:+,.2f} USD ({int(est[t][1])} restarts)" for t in sorted(est))
        ops.append(opp("partition", "Long-running sessions re-read a large, growing context on every call", "OBSERVED",
                       f"{len(heavy)} sessions with >150k-token context and >8 h or >=3 working directories; they cost ${s_usd:,.2f}, of which cache reads ${r_usd:,.2f}. "
                       f"Largest: {top[5]} calls, peak context {top[2]:,} tokens, {top[3]:.0f} h, {top[4]} directories. "
                       f"Not all of it is avoidable: replaying these sessions with a fresh session and a 20k-token handoff whenever context passes a threshold "
                       f"(ESTIMATED; same calls, cache reuse kept inside each phase, handoff written at the 1h price): {restart_txt}.",
                       s_usd, r_usd, "Split independent projects into separate sessions; keep shared facts in one small reference file; start fresh sessions per phase.",
                       "partition", f"for one week start a fresh session (with a written handoff) when context passes ~{best_t // 1000}k tokens and keep unrelated projects in separate sessions; "
                       "compare USD per completed task and task success with the previous week",
                       "medium", "low", "medium: work may need facts that lived only in the old context; keep a written handoff", overlaps=["cache_ttl"],
                       savings=max(0.0, est[best_t][0])))
    # --- large tool outputs kept in context
    big_tok = big_n = 0
    carry_usd = 0.0
    for (src, sid), seq in ses.items():
        for i, r in enumerate(seq):
            for name, size in r["results"]:
                if size >= 20_000:
                    big_n += 1
                    tok = size / 4
                    big_tok += tok
                    p = price(r["model"], table)
                    if p:
                        later = seq[i + 1:]
                        stay = 0
                        for prev, cur in zip([r] + later, later):  # carried until the context drops (compaction or new phase)
                            if ctx(cur) < 0.6 * ctx(prev):
                                break
                            stay += 1
                        carry_usd += tok * (p[0] + stay * p[1]) / 1e6
    if big_n:
        ops.append(opp("tool_compression", "Large tool outputs are carried in context for many later calls", "ESTIMATED",
                       f"{big_n} tool results of >=20k characters (~{big_tok:,.0f} tokens); processing them once and re-reading them from cache until the "
                       f"context next shrinks costs about ${carry_usd:,.2f} (estimate: 4 characters per token, cache-read price).",
                       carry_usd, carry_usd, "Return only errors, failing tests, counts and paths; keep the full output in a file and read it on demand.",
                       "tool_compression", "for one week cap tool output (tail/grep, or a compressor that keeps full logs on disk); compare tokens per task and task success",
                       "medium", "low", "low if the full log stays recoverable"))
    # --- repeated identical tool calls and polling
    rep = poll = 0
    rep_tools = {}
    for seq in ses.values():
        seen = {}
        for r in seq:
            for name, ih in r["tools"]:
                if name.lower().replace("_", "") in POLL_TOOLS:
                    poll += 1
                k = (name, ih)
                seen[k] = seen.get(k, 0) + 1
                if seen[k] > 1:
                    rep += 1
                    rep_tools[name] = rep_tools.get(name, 0) + 1
    n_tools = sum(len(r["tools"]) for r in calls)
    if n_tools and (poll >= 10 or rep >= max(10, 0.05 * n_tools)):
        avg_call = (total_usd / len(priced)) if priced else 0
        waste = (poll + rep) * avg_call
        top = ", ".join(f"{shown(k)} x{v}" for k, v in sorted(rep_tools.items(), key=lambda x: -x[1])[:4])
        ops.append(opp("polling", "Polling and repeated identical tool calls", "ESTIMATED",
                       f"{poll} status/poll calls and {rep} exact repeats of an earlier tool call (same tool, same input) out of {n_tools}; top repeats: {top or 'n/a'}. "
                       f"Upper bound ${waste:,.2f} at your average ${avg_call:.4f} per model call.",
                       waste, waste, "Wait for completion events instead of polling; reuse results of identical reads.", "event_completion",
                       "one week with notification-based waiting; compare calls per completed task", "low", "low", "none"))
    # --- premium models on small calls
    small = [r for r in priced if any(m in (r["model"] or "").lower() for m in PREMIUM) and r["out"] < 300 and not r["tools"]]
    prem = [r for r in priced if any(m in (r["model"] or "").lower() for m in PREMIUM)]
    if prem and len(small) >= 50:
        s_usd = sum(usd(r, table) for r in small)
        ops.append(opp("model_match", "Premium models answering short, tool-free turns", "HYPOTHESIZED",
                       f"{len(small)} of {len(prem)} premium-model calls produced <300 output tokens and no tool call (${s_usd:,.2f}). Short output does not prove the task was easy.",
                       s_usd, s_usd, "Route clearly routine work to a smaller capable model or lower effort; keep premium models for hard steps.", "task_classes",
                       "label one week of routine tasks 'basic' and run them on the smaller tier with your usual checks; compare verified success and USD",
                       "low", "low", "medium: a weaker model can fail silently; require the same acceptance checks"))
    # --- subagents and AI review
    wk = [r for r in calls if r["role"] in ("unmanaged_worker", "managed_worker")]
    rv = [r for r in calls if r["role"] == "review"]
    deployments = sum(r["subagents"] for r in calls)
    wk_usd = sum(usd(r, table) or (r["cost"] or 0) for r in wk)
    if deployments >= 10 or wk_usd > 0.2 * max(total_usd, 1e-9):
        unm = sum(usd(r, table) or 0 for r in wk if r["role"] == "unmanaged_worker")
        ops.append(opp("bounded_workers", "Subagents run with full, growing contexts and no executable acceptance check on record", "OBSERVED",
                       f"{deployments} subagent deployments; worker spend ${wk_usd:,.2f} ({wk_usd / max(total_usd, 1e-9):.0%} of total), of which unmanaged ${unm:,.2f}. "
                       f"Task outcomes are not in the logs: success and false-completion rates are UNAVAILABLE.",
                       wk_usd, unm, "Give each worker a small context pack and an executable acceptance check; retry only failed steps.", "bounded_workers",
                       "rerun 10 representative worker tasks both ways with the same model and the same check; compare USD per verified task",
                       "medium", "medium", "medium: bounded workers can miss context; measured -0.17 to +0.13 success swings per experiment on our benchmark"))
    if rv and sum(usd(r, table) or (r["cost"] or 0) for r in rv) > 0:
        rv_usd = sum(usd(r, table) or (r["cost"] or 0) for r in rv)
        ops.append(opp("deterministic_checks", "Paying a model to review work that a test could check", "OBSERVED",
                       f"{len(rv)} review calls, ${rv_usd:,.2f}.", rv_usd, rv_usd, "Replace review with executable checks where the property is checkable; keep review for the rest.",
                       "deterministic_checks", "for tasks with a test or schema, run the check instead of review for one week; compare escaped defects and USD",
                       "high", "low", "medium: some properties need semantic review; never drop security checks"))
    # --- external APIs
    if ext:
        paid = [e for e in ext if e["cost"]]
        e_usd = sum(e["cost"] for e in paid)
        fails = [e for e in paid if e["status"] not in ("ok", "success", "succeeded", "completed", "200")]
        dup, storms = [], 0
        by = {}
        for e in sorted(ext, key=lambda e: e["ts"] or 0):
            if not e["key"]:
                continue
            for o in by.get((e["provider"], e["key"]), []):
                if e["ts"] and o["ts"] and e["ts"] - o["ts"] <= 600 and o["status"] in ("ok", "success", "succeeded", "completed", "200") and not e["intentional_variant"]:
                    dup.append(e); break
            by.setdefault((e["provider"], e["key"]), []).append(e)
        for k, v in by.items():
            f = [x for x in v if x["status"] not in ("ok", "success", "succeeded", "completed", "200")]
            if len(f) >= 3:
                storms += 1
        polls = sum(1 for e in ext if e["kind"] in ("poll", "status"))
        creative = {"image", "video", "audio", "generation"}
        dup_creative = [e for e in dup if e["kind"] in creative]
        dup_other = [e for e in dup if e["kind"] not in creative]
        waste = sum(e["cost"] or 0 for e in fails) + sum(e["cost"] or 0 for e in dup_other)
        maybe = sum(e["cost"] or 0 for e in dup_creative)
        if waste + maybe > 0.02 * max(e_usd, 1e-9) or polls > 50:
            ops.append(opp("external_dedup", "External API spend on failed requests, retry storms and repeated requests", "OBSERVED",
                           f"external spend ${e_usd:,.2f} over {len(paid)} paid requests; failed paid requests ${sum(e['cost'] or 0 for e in fails):,.2f}; "
                           f"{storms} retry storms (>=3 failures of one request); {len(dup_other)} repeats of a request that had already succeeded within 10 min; "
                           f"{len(dup_creative)} repeated creative generations (${maybe:,.2f}) NOT counted as waste: identical prompts may intentionally produce different outputs; "
                           f"{polls} status polls.", e_usd, waste, "Stop retrying after 2 failures with backoff; check for an existing result before re-requesting; confirm before paid regenerations.",
                           "external_dedup", "one week with a retry limit and a duplicate check in your wrapper; compare spend per accepted asset", "medium", "medium",
                           "low; never reuse another user's or a private asset"))
    # --- verified comparison: is TaskRail cheaper than native for this user?
    if comp:
        arms = {}
        for r in comp:
            a = arms.setdefault(r["arm"], [0, 0.0, 0])
            a[0] += 1; a[1] += float(r.get("usd") or r.get("cost_usd") or 0); a[2] += 1 if r.get("success") else 0
        names = sorted(arms)
        if len(names) == 2:
            per = {n: (arms[n][1] / arms[n][2] if arms[n][2] else float("inf")) for n in names}
            cheap, dear = sorted(names, key=lambda n: per[n])
            lo, hi = shown(cheap), shown(dear)
            ops.append(opp("native" if "native" in cheap.lower() else "bounded_workers",
                           f"Measured: {lo} costs less per verified outcome than {hi}", "VERIFIED",
                           f"{lo}: {arms[cheap][2]}/{arms[cheap][0]} verified, ${per[cheap]:.4f} per verified; {hi}: {arms[dear][2]}/{arms[dear][0]}, ${per[dear]:.4f}.",
                           arms[dear][1], arms[dear][1], f"Prefer {lo} for this workload.", "native" if "native" in cheap.lower() else "bounded_workers",
                           "none: already measured; re-measure if the workload changes", "high", "low", "none",
                           savings=max(0.0, (per[dear] - per[cheap]) * min(arms[dear][2], arms[cheap][2])) if arms[cheap][2] and arms[dear][2] else None))
    return ops


def rank(ops):
    w = {"VERIFIED": 1.0, "OBSERVED": 0.8, "ESTIMATED": 0.6, "HYPOTHESIZED": 0.3}
    c = {"high": 1.0, "medium": 0.7, "low": 0.4}
    e = {"low": 1.0, "medium": 0.8, "high": 0.6}
    for o in ops:
        o["score"] = (o["savings_usd"] if o["savings_usd"] is not None else o["addressable_usd"]) * w[o["status"]] * c[o["confidence"]] * e[o["effort"]]
    return sorted(ops, key=lambda o: -o["score"])


# ----------------------------------------------------------------------------- report
def assess(a):
    t0 = time.perf_counter()
    table = dict(PRICES)
    if a.prices:
        table.update({k: tuple(v) for k, v in json.loads(pathlib.Path(a.prices).read_text(encoding="utf-8")).items()})
    omit = set(filter(None, (a.omit or "").split(",")))
    home = pathlib.Path.home()
    rd = Reader(None if a.no_cache else (a.cache_dir or home / ".taskrail" / "optimize_cache"))
    src = {"claude": a.claude_dir or (home / ".claude" / "projects" if a.discover else None),
           "codex": a.codex_dir or (home / ".codex" / "sessions" if a.discover else None),
           "openclaw": a.openclaw_dir or (home / ".openclaw" / "agents" if a.discover else None)}
    ledgers = list(a.ledger or [])
    if a.discover and not ledgers:
        cfg = home / ".taskrail" / "router.json"
        if cfg.exists():  # only the spend_log path fields are read; key files are never opened
            try:
                c = json.loads(cfg.read_text(encoding="utf-8"))
                paths = {c.get("spend_log")} | {x.get("spend_log") for x in (c.get("accounts") or {}).values() if isinstance(x, dict)}
                ledgers = [str((cfg.parent / p) if not os.path.isabs(os.path.expanduser(p)) else os.path.expanduser(p)) for p in paths if p]
                ledgers = [p for p in ledgers if os.path.isfile(p)]
            except (ValueError, OSError):
                pass
    lo, hi, plabel = period_bounds(a.period)
    if lo is None and a.period != "session":
        raise SystemExit("--period: use 24h, 7d, 30d, all, session or YYYY-MM-DD:YYYY-MM-DD")
    calls, coverage = [], {}
    pats = {"claude": ["*/*.jsonl", "*/*/subagents/*.jsonl"], "codex": ["**/rollout-*.jsonl"], "openclaw": ["*/sessions/*.jsonl"]}
    fns = {"claude": parse_claude_file, "codex": parse_codex_file, "openclaw": parse_openclaw_file}
    for name, root in src.items():
        if name in omit:
            coverage[name] = "omitted by user"; continue
        if not root or not pathlib.Path(root).is_dir():
            coverage[name] = "unavailable"; continue
        files = sorted({f for p in pats[name] for f in glob.glob(str(pathlib.Path(root) / p), recursive=True)})
        if lo:
            files = [f for f in files if os.path.getmtime(f) >= lo]  # a file untouched since the period began holds no calls in it
        n0 = len(calls)
        for f in files:
            calls += [r for r in rd.parse(f, fns[name])]
        coverage[name] = f"{len(files)} files, {len(calls) - n0} model calls"
    if "taskrail" in omit:
        coverage["taskrail ledger"] = "omitted by user"
    elif ledgers:
        n0 = len(calls)
        for f in ledgers:
            calls += rd.parse(f, parse_ledger_file)
        coverage["taskrail ledger"] = f"{len(ledgers)} ledger(s), {len(calls) - n0} settled calls"
    else:
        coverage["taskrail ledger"] = "unavailable"
    if lo is None:  # most recent session only
        last = max(calls, key=lambda r: r["ts"] or 0, default=None)
        calls = [r for r in calls if last and r["session"] == last["session"]]
    else:
        calls = [r for r in calls if r["ts"] is None or lo <= r["ts"] <= hi]
    ext = []
    if a.external and "external" not in omit:
        ext = [e for e in parse_external(a.external) if e["ts"] is None or lo is None or lo <= e["ts"] <= hi]
        coverage["external APIs"] = f"{len(ext)} receipts"
    else:
        coverage["external APIs"] = "omitted by user" if "external" in omit else "unavailable (no receipts given; external spend is NOT zero, it is unmeasured)"
    comp = [json.loads(l) for l in pathlib.Path(a.comparison).read_text(encoding="utf-8").splitlines() if l.strip()] if a.comparison else []

    priced = [r for r in calls if usd(r, table) is not None]
    unpriced = len(calls) - len(priced)
    tot = dict(fresh=0, read=0, write=0, out=0)
    for r in priced:
        for k, v in parts(r, table).items():
            tot[k] += v
    total_usd = sum(tot.values())
    tokens = dict(fresh=sum(r["fresh"] for r in calls), read=sum(r["read"] for r in calls),
                  write=sum(r["w5"] + r["w1h"] + r["wother"] for r in calls), out=sum(r["out"] for r in calls),
                  reasoning=sum(r["reasoning"] for r in calls))
    proc = tokens["fresh"] + tokens["read"] + tokens["write"]
    roles = {}
    for r in calls:
        x = roles.setdefault(r["role"], [0, 0.0, 0])
        x[0] += 1; x[1] += usd(r, table) or 0; x[2] += ctx(r) + r["out"]
    ext_usd = sum(e["cost"] or 0 for e in ext)
    ops = rank(detect(calls, ext, comp, table, total_usd + ext_usd))
    reported = sum(r["cost"] for r in calls if r["cost"] is not None)
    overhead = dict(seconds=round(time.perf_counter() - t0, 2), files_parsed=rd.files, files_from_cache=rd.cached_files, bytes_read=rd.bytes, model_tokens=0)
    return dict(version=VERSION, period=plabel, coverage=coverage, calls=len(calls), unpriced_calls=unpriced, tokens=tokens, processed=proc,
                usd=dict(total=total_usd, **tot), reported_cost_usd=reported or None, roles=roles, external_usd=ext_usd if ext else None,
                runtimes=sorted({r["runtime"] for r in calls}), models=sorted({shown(r["model"]) for r in calls if r["model"]}),
                opportunities=ops, overhead=overhead, verified_outcomes=None, cache=cache_econ(calls, table),
                unpriced_models=sorted({shown(r["model"] or "(unnamed)") for r in calls if usd(r, table) is None}))


ROLE_NAMES = {"parent": "A. parent / interactive sessions", "managed_worker": "B. TaskRail-managed workers", "unmanaged_worker": "C. unmanaged workers (subagents, exec runs)",
              "review": "D. verification and review calls", "compression": "E. compression and retrieval"}


def render(res, top_n=3):
    u, t = res["usd"], res["tokens"]
    L = ["# TaskRail workflow assessment", "",
         f"Analysis period: {res['period']}  ", f"Runtimes found: {', '.join(res['runtimes']) or 'none'}  ",
         "Data coverage: " + "; ".join(f"{k}: {v}" for k, v in res["coverage"].items()) + "  ",
         f"Measurement limitations: USD is MODELED at list prices from token counts (subscription plans are not billed this way); "
         f"{res['unpriced_calls']} calls have no known price and are excluded from USD, not counted as free"
         + (f" (models: {', '.join(res['unpriced_models'][:6])}; add prices with --prices, see full names with --raw)" if res['unpriced_calls'] else "") + "; task outcomes are not in runtime logs, "
         "so verified productivity is unavailable unless you supply results.", ""]
    if not res["calls"] and res["external_usd"] is None and not res["opportunities"]:
        L += ["No usage records were found for this period. Point the assessment at your logs (see SKILL.md) or widen --period.", ""]
        return "\n".join(L) + "\n"
    share = t["read"] / res["processed"] if res["processed"] else 0
    L += ["## Current resource profile", "",
          f"- Processed input tokens: {res['processed']:,} (fresh {t['fresh']:,}; cache read {t['read']:,} = {share:.0%}; cache write {t['write']:,})",
          f"- Output tokens: {t['out']:,}" + (f" (of which reasoning {t['reasoning']:,})" if t["reasoning"] else ""),
          f"- Modeled list-price cost: ${u['total']:,.2f} = fresh ${u['fresh']:,.2f} + cache read ${u['read']:,.2f} + cache write ${u['write']:,.2f} + output ${u['out']:,.2f}",
          "- Provider-reported cost where logged: " + (f"${res['reported_cost_usd']:,.2f}" if res["reported_cost_usd"] else "not logged"),
          "- External API spend: " + (f"${res['external_usd']:,.2f}" if res["external_usd"] is not None else "unmeasured"),
          "- Verified outcomes: unavailable (no outcome records)", "", "| accounting boundary | model calls | tokens | modeled USD |", "|---|---|---|---|"]
    for k, name in ROLE_NAMES.items():
        x = res["roles"].get(k)
        L.append(f"| {name} | {x[0]:,} | {x[2]:,} | ${x[1]:,.2f} |" if x else f"| {name} | none observed | | |")
    L.append(f"| F. external APIs | | | {('$%.2f' % res['external_usd']) if res['external_usd'] is not None else 'unmeasured'} |")
    L.append(f"| G. total recurring | {res['calls']:,} | | ${u['total'] + (res['external_usd'] or 0):,.2f} |")
    c = res["cache"]
    if c["calls"]:
        L += ["", "## Cache economics", "",
              f"- {c['hit_share']:.0%} of processed input was read from cache; cache reads are {c['read_share_usd']:.0%} and cache writes {c['write_share_usd']:.0%} of modeled cost. "
              "A high hit share is not by itself good: a large cached context re-read on every call still adds up.",
              f"- Cache writes by retention: 5-minute {c['writes_5m']:,}, 1-hour {c['writes_1h']:,}, unspecified {c['writes_other']:,} tokens.",
              f"- Idle gaps between calls: {c['gaps_5_60min']:,} of 5-60 minutes, {c['gaps_over_1h']:,} over an hour; {c['rebuilds']} prefix rebuilds after a 5-60 minute gap.",
              f"- Replaying your request intervals (ESTIMATED): all-1h retention would change cost by {-c['ttl_1h_delta_usd']:+,.2f} USD; all-5m retention by {-c['ttl_5m_delta_usd']:+,.2f} USD "
              "(negative = cheaper). Only applies where your runtime lets you choose retention."]
    L += ["", "One-time development and setup cannot be told apart from recurring work in runtime logs; tag such sessions and use --omit or a period to separate them.", ""]
    ops = res["opportunities"]
    if not ops:
        L += ["## Result", "", "No material avoidable expenditure was found in these records. Keep your current setup; TaskRail is not needed for this workload.", ""]
    else:
        L += ["## Largest optimization opportunities", ""]
        for i, o in enumerate(ops[:top_n], 1):
            cap, ev = CAPABILITIES[o["capability"]]
            sv = f"; estimated saving ${o['savings_usd']:,.2f}" if o["savings_usd"] is not None else ""
            L += [f"### {i}. {o['title']} [{o['status']}]", "",
                  f"- What we observed: {o['evidence']}",
                  f"- Spend involved: ${o['current_usd']:,.2f}; addressable (an upper bound, not a saving): ${o['addressable_usd']:,.2f}{sv}",
                  f"- What we recommend: {o['intervention']}",
                  f"- Capability: {cap}. Evidence status: {ev}",
                  f"- How we would measure it: {o['experiment']}",
                  f"- Confidence {o['confidence']}, effort {o['effort']}; quality risk: {o['quality_risk']}; security risk: {o['security_risk']}"
                  + (f"; overlaps with: {', '.join(o['overlaps'])} (do not add these amounts)" if o["overlaps"] else ""), ""]
        if len(ops) > top_n:
            L += ["Further findings (lower ranked): " + "; ".join(f"{o['title']} [{o['status']}]" for o in ops[top_n:]), ""]
        f = ops[0]
        L += ["## Recommended first experiment", "",
              "- Baseline: your current setup, same kind of work, same model.", f"- Intervention: {f['intervention']}",
              f"- Expected benefit: up to ${f['addressable_usd']:,.2f} of addressable spend in a comparable period ({f['status']}; not a promise).",
              "- Acceptance criteria: verified task success not lower than baseline (same tests or checks); lower USD per verified task.",
              "- Required permissions: none to read; your approval before any configuration change or paid run.",
              "- Resource budget: the work you would do anyway; no extra paid runs unless you approve a cap.",
              "- Rollback: revert the one setting changed; nothing else is modified.", "",
              "## Personalized configuration", "",
              "Enable only: " + ", ".join(dict.fromkeys(CAPABILITIES[o["capability"]][0] for o in ops[:top_n])) + ". Leave everything else off.", ""]
    ov = res["overhead"]
    approx = (len("\n".join(L)) + 400) // 4
    L += [f"_Assessment cost: the script used 0 model tokens; the agent that runs it and reads this report processes about {approx:,} tokens for the report plus its own turn overhead (not measured here); {ov['files_parsed']} files parsed ({ov['bytes_read'] / 1e6:,.1f} MB), {ov['files_from_cache']} from cache, {ov['seconds']} s. "
          "Labels: OBSERVED = in your records; ESTIMATED = computed with stated assumptions; HYPOTHESIZED = plausible, unmeasured; VERIFIED = controlled comparison._", ""]
    return "\n".join(L) + "\n"


def receipt(res):
    """Baseline receipt for later before/after comparisons. Aggregates only: no paths, prompts or session contents."""
    return dict(kind="taskrail-optimize-baseline", version=res["version"], created=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                period=res["period"], runtimes=res["runtimes"], models=res["models"], coverage=res["coverage"], calls=res["calls"],
                tokens=res["tokens"], usd_modeled=res["usd"], usd_external=res["external_usd"],
                accounting={k: dict(calls=v[0], tokens=v[2], usd=round(v[1], 4)) for k, v in res["roles"].items()},
                verified_outcomes=res["verified_outcomes"], cost_assumptions="list prices per 1M tokens, assess.py PRICES table",
                workflow_categories=[o["key"] for o in res["opportunities"]], uncertainty="USD MODELED; outcomes unavailable unless supplied",
                **({"redaction": res["redaction"]} if "redaction" in res else {}))


def shareable(res):
    """The result as it may be shared, with a note on what was done to it."""
    if RAW:
        note = "NOT redacted (--raw): names are shown as recorded. Do not share this."
    elif redact:
        res, note = redact.redact(res), redact.NOTICE
    else:
        note = "The taskrail package was not found, so names that are not well known are shown as hashes (name-...). Read this before sharing."
    return {**res, "redaction": {"redacted": not RAW, "notice": note}}


def main(argv=None):
    global RAW
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--discover", action="store_true", help="look in the default runtime log locations (read-only)")
    ap.add_argument("--period", default="7d", help="24h, 7d, 30d, all, session, or YYYY-MM-DD:YYYY-MM-DD (default 7d)")
    for k in ("claude-dir", "codex-dir", "openclaw-dir", "external", "comparison", "prices", "cache-dir", "out", "receipt", "omit"):
        ap.add_argument("--" + k)
    ap.add_argument("--ledger", action="append")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--json", action="store_true", help="print the full result as JSON instead of the report")
    ap.add_argument("--raw", action="store_true", help="do not redact names in the output (private use only)")
    a = ap.parse_args(argv)
    RAW = a.raw
    if RAW:
        print("WARNING: --raw: this output is NOT redacted. Do not share it.", file=sys.stderr)
    res = shareable(assess(a))
    txt = render(res, a.top) + f"\n## Redaction\n{res['redaction']['notice']}\n"
    if a.out:
        pathlib.Path(a.out).write_text(txt, encoding="utf-8")
    if a.receipt:
        pathlib.Path(a.receipt).write_text(json.dumps(receipt(res), indent=1), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace") if hasattr(sys.stdout, "reconfigure") else None
    print(json.dumps(res, indent=1, default=str) if a.json else txt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
