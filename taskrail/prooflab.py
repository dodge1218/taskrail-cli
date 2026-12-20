"""Proof Lab: a small, versioned way to benchmark baseline vs TaskRail on your own workload and contribute the result.

What it is: a JSON schema (`data/benchmark-1.schema.json`), a deterministic summariser, a sanitiser, a validator, a table generator and
two helpers that build a submission from TaskRail's own execution receipts (`proof.json`). What it is NOT: a new accounting system. Cost fields
reuse the resource ledger's quality labels (observed, calculated, reported, estimated, unavailable) and are never merged: cash, ledger (list
price x provider usage), API-equivalent, free credit, compute and subscription tokens each get their own columns.

Evidence classes are kept apart everywhere (files, tables, validation): controlled experiments, observational production measurements,
independent replications. A summary never says "parity". It reports the success delta, an interval, and whether the intervals overlap.

Stdlib only. Everything here is deterministic: the same submission always yields the same summary and the same tables.
"""
from __future__ import annotations

import argparse, hashlib, json, math, pathlib, re, sys

from .resources import QUALITY

SCHEMA_ID = "taskrail.benchmark/1"
CLASSES = ("controlled", "observational", "replication")
COST_KINDS = ("cash_usd", "ledger_usd", "api_equivalent_usd", "free_credit_usd", "compute_usd", "subscription_tokens")
COST_LABEL = {"cash_usd": "cash $", "ledger_usd": "ledger $ (list price x usage)", "api_equivalent_usd": "API-equivalent $ (reference)",
              "free_credit_usd": "free-credit $", "compute_usd": "compute $", "subscription_tokens": "subscription tokens"}
ROOT = pathlib.Path(__file__).resolve().parent


def sha256_text(s):
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()


def load_schema():
    return json.loads((ROOT / "data" / "benchmark-1.schema.json").read_text(encoding="utf-8"))


# ----------------------------------------------------------------------------------------------------------------------- schema validator
def _type_ok(v, t):
    if t == "object": return isinstance(v, dict)
    if t == "array": return isinstance(v, list)
    if t == "string": return isinstance(v, str)
    if t == "boolean": return isinstance(v, bool)
    if t == "integer": return isinstance(v, int) and not isinstance(v, bool)
    if t == "number": return isinstance(v, (int, float)) and not isinstance(v, bool)
    return True


def check_schema(inst, schema=None, root=None, path="$"):
    """Validate the JSON-Schema subset used by benchmark-1 (type, enum, const, required, properties, additionalProperties, items, minItems,
    minimum, maxLength, pattern, local $ref). Returns a list of error strings; empty means valid."""
    schema = schema if schema is not None else load_schema()
    root = root if root is not None else schema
    errs = []
    if "$ref" in schema:
        node = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part]
        return check_schema(inst, node, root, path)
    if "const" in schema and inst != schema["const"]:
        errs.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and inst not in schema["enum"]:
        errs.append(f"{path}: {inst!r} not one of {schema['enum']}")
    t = schema.get("type")
    if t and not _type_ok(inst, t):
        return errs + [f"{path}: expected {t}, got {type(inst).__name__}"]
    if isinstance(inst, str):
        if "maxLength" in schema and len(inst) > schema["maxLength"]:
            errs.append(f"{path}: longer than {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], inst):
            errs.append(f"{path}: {inst!r} does not match {schema['pattern']}")
    if isinstance(inst, (int, float)) and not isinstance(inst, bool) and "minimum" in schema and inst < schema["minimum"]:
        errs.append(f"{path}: below minimum {schema['minimum']}")
    if isinstance(inst, list):
        if "minItems" in schema and len(inst) < schema["minItems"]:
            errs.append(f"{path}: needs at least {schema['minItems']} items")
        if "items" in schema:
            for i, x in enumerate(inst):
                errs += check_schema(x, schema["items"], root, f"{path}[{i}]")
    if isinstance(inst, dict):
        for k in schema.get("required", []):
            if k not in inst:
                errs.append(f"{path}: missing required '{k}'")
        props = schema.get("properties", {})
        for k, v in inst.items():
            if k in props:
                errs += check_schema(v, props[k], root, f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errs.append(f"{path}: unexpected field '{k}'")
    return errs


# ------------------------------------------------------------------------------------------------------------------------------ statistics
def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def _r(x, nd=6):
    return None if x is None else round(x, nd)


def _worst(qs):
    order = {q: i for i, q in enumerate(QUALITY)}
    return max(qs, key=lambda q: order[q]) if qs else "unavailable"


def _cost_of(run, kind):
    c = (run.get("cost") or {}).get(kind)
    return None if c is None else (c["value"], c["quality"])


def _arm_summary(runs):
    n = len(runs)
    ok = sum(1 for r in runs if r["success"] and r["verification"]["verified"] and r["verification"]["method"] != "none")
    lo, hi = wilson(ok, n)
    tok = sum(r["tokens"]["processed"] for r in runs)
    out = {"runs": n, "verified_successes": ok, "success_rate": _r(ok / n), "success_ci95": [_r(lo), _r(hi)],
           "tokens_per_run": _r(tok / n, 1), "tokens_per_verified_success": _r(tok / ok, 1) if ok else None,
           "token_quality": _worst([r["tokens"]["quality"] for r in runs])}
    calls = [r["calls"] for r in runs if "calls" in r]
    if len(calls) == n:
        out["calls_per_run"] = _r(sum(calls) / n, 2)
    costs = {}
    for kind in COST_KINDS:
        vals = [_cost_of(r, kind) for r in runs]
        if all(v is not None for v in vals):  # a cost kind is reported only when every run of the arm has it: no silent partial sums
            tot = sum(v[0] for v in vals)
            costs[kind] = {"per_run": _r(tot / n, 6), "per_verified_success": _r(tot / ok, 6) if ok else None,
                           "quality": _worst([v[1] for v in vals])}
    if costs:
        out["cost"] = costs
    hr = [r["human_review_minutes"] for r in runs if "human_review_minutes" in r]
    if hr:
        out["human_review_minutes_total"] = _r(sum(hr), 2)
    if any("outcome" in r for r in runs):
        cnt = {k: sum(1 for r in runs if r.get("outcome") == k) for k in ("verified", "false_positive", "rejected", "inconclusive")}
        out["outcomes"] = cnt
        flagged = cnt["verified"] + cnt["false_positive"]
        out["false_positive_rate"] = _r(cnt["false_positive"] / flagged) if flagged else None
        out["cost_per_verified_outcome"] = {k: _r(v["per_run"] * n / cnt["verified"], 6) for k, v in costs.items()} if cnt["verified"] else None
    return out


def _pct(new, old):
    return None if not old or new is None else _r((new - old) / old * 100, 2)


def newcombe_paired(a, b, c, d, z=1.96):
    """Newcombe (1998, method 10) confidence interval for the difference of two paired proportions.
    a = both succeed, b = baseline only, c = treatment only, d = neither. Returns (delta = p_treatment - p_baseline, lo, hi)."""
    n = a + b + c + d
    p1, p2 = (a + b) / n, (a + c) / n  # p1 baseline, p2 treatment
    l1, u1 = wilson(a + b, n, z)
    l2, u2 = wilson(a + c, n, z)
    den = math.sqrt((a + b) * (c + d) * (a + c) * (b + d))
    phi = 0.0 if den == 0 else (a * d - b * c) / den
    delta = p2 - p1
    lo = delta - math.sqrt(max(0.0, (p2 - l2) ** 2 + (u1 - p1) ** 2 - 2 * phi * (p2 - l2) * (u1 - p1)))
    hi = delta + math.sqrt(max(0.0, (u2 - p2) ** 2 + (p1 - l1) ** 2 - 2 * phi * (u2 - p2) * (p1 - l1)))
    return delta, max(-1.0, lo), min(1.0, hi)


_BOOT_SEED, _BOOT_N = 20261220, 2000


def _boot_ratio(num_t, den_t, num_b, den_b):
    """Percentile 95% interval of the percent change of a ratio of sums (treatment vs baseline), resampling PAIRS. Deterministic (fixed seed, no
    library randomness beyond the Mersenne Twister's random())."""
    import random
    n = len(num_t)
    rng = random.Random(_BOOT_SEED)
    out = []
    for _ in range(_BOOT_N):
        idx = [int(rng.random() * n) for _ in range(n)]
        dt, db = sum(den_t[i] for i in idx), sum(den_b[i] for i in idx)
        if not dt or not db:
            continue
        nb = sum(num_b[i] for i in idx)
        if not nb:
            continue
        out.append(((sum(num_t[i] for i in idx) / dt) / (nb / db) - 1) * 100)
    if len(out) < _BOOT_N // 2:
        return None
    out.sort()
    return [_r(out[int(0.025 * len(out))], 2), _r(out[int(0.975 * len(out)) - 1], 2)]


def _ok(r):
    return 1 if (r["success"] and r["verification"]["verified"] and r["verification"]["method"] != "none") else 0


def _pairs(sub, base_id, arm_id):
    """Runs paired by (task, block): only keys with exactly one run in each of the two arms are used."""
    def idx(arm):
        d, dup = {}, set()
        for r in sub["runs"]:
            if r["arm"] == arm and "block" in r:
                k = (r["task"], r["block"])
                dup.add(k) if k in d else d.__setitem__(k, r)
        return {k: v for k, v in d.items() if k not in dup}
    ib, it = idx(base_id), idx(arm_id)
    return [(ib[k], it[k]) for k in sorted(set(ib) & set(it))]


def _paired(sub, base_id, arm_id):
    pr = _pairs(sub, base_id, arm_id)
    if len(pr) < 5:
        return None
    n = len(pr)
    a = sum(1 for b, t in pr if _ok(b) and _ok(t)); b_ = sum(1 for b, t in pr if _ok(b) and not _ok(t))
    c = sum(1 for b, t in pr if not _ok(b) and _ok(t)); d = n - a - b_ - c
    delta, lo, hi = newcombe_paired(a, b_, c, d)
    out = {"pairs": n, "pairing": "same task and block in both arms", "table": {"both": a, "baseline_only": b_, "treatment_only": c, "neither": d},
           "success_delta": _r(delta), "success_delta_ci95": [_r(lo), _r(hi)], "method": "Newcombe 1998 method 10 (paired Wilson)"}
    tok_b, tok_t = [x["tokens"]["processed"] for x, _ in pr], [y["tokens"]["processed"] for _, y in pr]
    tb = [x["tokens"]["processed"] for x, _ in pr]; tt = [y["tokens"]["processed"] for _, y in pr]
    ones = [1] * n
    out["tokens_per_run_change_pct_ci95"] = _boot_ratio(tt, ones, tb, ones)
    sb, st = [_ok(x) for x, _ in pr], [_ok(y) for _, y in pr]
    out["tokens_per_verified_success_change_pct_ci95"] = _boot_ratio(tt, st, tb, sb)
    cost = {}
    for kind in COST_KINDS:
        if all(_cost_of(x, kind) is not None and _cost_of(y, kind) is not None for x, y in pr):
            cb = [_cost_of(x, kind)[0] for x, _ in pr]; ct = [_cost_of(y, kind)[0] for _, y in pr]
            cost[kind] = {"per_run_change_pct_ci95": _boot_ratio(ct, ones, cb, ones), "per_verified_success_change_pct_ci95": _boot_ratio(ct, st, cb, sb)}
    if cost:
        out["cost_change_ci95"] = cost
    del tok_b, tok_t
    return out


def _reading(paired, margin, unpaired_overlap, direction):
    if paired:
        lo, hi = paired["success_delta_ci95"]
        if margin is not None:
            if lo > -margin:
                return f"non-inferior at margin {margin:g} (paired 95% CI lower bound {lo:+.3f})"
            return f"non-inferiority NOT established at margin {margin:g} (paired 95% CI lower bound {lo:+.3f})"
        if lo > 0:
            return "treatment higher (paired 95% CI excludes 0)"
        if hi < 0:
            return "treatment lower (paired 95% CI excludes 0)"
        return "inconclusive: paired 95% CI includes 0 (no equivalence or non-inferiority claim)"
    return ("inconclusive (unpaired; overlapping intervals are not evidence of equivalence)" if unpaired_overlap
            else f"{direction} (unpaired intervals do not overlap)")


def summarize(sub):
    """Deterministic summary: per-arm aggregates and every non-baseline arm versus the baseline. Where runs are paired (same task and block in both
    arms) the quality comparison uses a paired interval; overlapping unpaired intervals are never read as equivalence."""
    by = {a["id"]: [r for r in sub["runs"] if r["arm"] == a["id"]] for a in sub["arms"]}
    arms = {a: _arm_summary(rs) for a, rs in by.items() if rs}
    base = arms.get(sub["baseline_arm"])
    vs = {}
    if base:
        for a, s in arms.items():
            if a == sub["baseline_arm"]:
                continue
            overlap = not (s["success_ci95"][1] < base["success_ci95"][0] or base["success_ci95"][1] < s["success_ci95"][0])
            d = {"tokens_per_run_change_pct": _pct(s["tokens_per_run"], base["tokens_per_run"]),
                 "tokens_per_verified_success_change_pct": _pct(s["tokens_per_verified_success"], base["tokens_per_verified_success"]),
                 "success_rate_delta": _r(s["success_rate"] - base["success_rate"]), "success_ci_overlap": overlap}
            pd = _paired(sub, sub["baseline_arm"], a)
            if pd:
                d["paired"] = pd
            d["quality_reading"] = _reading(pd, sub.get("noninferiority_margin"), overlap, "treatment higher" if s["success_rate"] > base["success_rate"] else "treatment lower")
            cc = {}
            for kind, c in s.get("cost", {}).items():
                b = base.get("cost", {}).get(kind)
                if b:
                    cc[kind] = {"per_run_change_pct": _pct(c["per_run"], b["per_run"]),
                                "per_verified_success_change_pct": _pct(c["per_verified_success"], b["per_verified_success"])}
            if cc:
                d["cost_change"] = cc
            vs[a] = d
    return {"arms": arms, "versus_baseline": vs}


# ---------------------------------------------------------------------------------------------------------------------------- sanitising
_PATTERNS = [
    (re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"']+"), "~"),
    (re.compile(r"/(?:home|Users)/[^/\s\"']+"), "~"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "<email>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "<key>"),
    (re.compile(r"\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}"), "<key>"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "<key>"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"), "<key>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<ip>"),
]
_SCAN = [p for p, _ in _PATTERNS] + [re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")]


def sanitize_text(s):
    for p, rep in _PATTERNS:
        s = p.sub(rep, s)
    return s


def sanitize(obj):
    if isinstance(obj, str):
        return sanitize_text(obj)
    if isinstance(obj, list):
        return [sanitize(x) for x in obj]
    if isinstance(obj, dict):
        return {k: sanitize(v) for k, v in obj.items()}
    return obj


def scan_private(obj, path="$"):
    """Findings for text that must not be published (paths with a user name, emails, key shapes, IPs)."""
    found = []
    if isinstance(obj, str):
        for p in _SCAN:
            m = p.search(obj)
            if m:
                found.append(f"{path}: private-looking text ({p.pattern[:24]}...)")
                break
    elif isinstance(obj, list):
        for i, x in enumerate(obj):
            found += scan_private(x, f"{path}[{i}]")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            found += scan_private(v, f"{path}.{k}")
    return found


# ---------------------------------------------------------------------------------------------------------------------------- validation
def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def validate_submission(sub, known_ids=None):
    errs = check_schema(sub)
    if errs:
        return errs
    ids = [a["id"] for a in sub["arms"]]
    if len(set(ids)) != len(ids):
        errs.append("duplicate arm id")
    if sub["baseline_arm"] not in ids:
        errs.append(f"baseline_arm {sub['baseline_arm']!r} is not an arm")
    rid = [r["run_id"] for r in sub["runs"]]
    if len(set(rid)) != len(rid):
        errs.append("duplicate run_id")
    for r in sub["runs"]:
        if r["arm"] not in ids:
            errs.append(f"run {r['run_id']}: unknown arm {r['arm']!r}")
        if r["success"] and not r["verification"]["verified"]:
            errs.append(f"run {r['run_id']}: success=true without verified=true (counted as not verified; fix or set success=false)")
        if r["verification"]["verified"] and r["verification"]["method"] == "none":
            errs.append(f"run {r['run_id']}: verified=true needs a verification method")
        if r["verification"]["method"] == "acceptance_check" and not r["verification"].get("receipt"):
            errs.append(f"run {r['run_id']}: acceptance_check needs a receipt")
    for a in ids:
        if not any(r["arm"] == a for r in sub["runs"]):
            errs.append(f"arm {a!r} has no runs")
    if sub["evidence_class"] == "replication":
        if "replicates" not in sub:
            errs.append("a replication must name the submission it replicates ('replicates')")
        elif known_ids is not None and sub["replicates"] not in known_ids:
            errs.append(f"replicates unknown submission {sub['replicates']!r}")
    elif "replicates" in sub:
        errs.append("'replicates' is only for evidence_class=replication")
    errs += scan_private(sub)
    if not errs and canonical(sub["summary"]) != canonical(summarize(sub)):
        errs.append("stored summary does not match the recomputed summary (run: taskrail-bench summarize --write FILE)")
    return errs


# ------------------------------------------------------------------------------------------------------------------------------- tables
def _fmt_money(v, kind):
    if v is None:
        return "-"
    return f"{int(round(v)):,}" if kind == "subscription_tokens" else f"${v:.4f}"


def _pc(x):
    return "" if x is None else f" ({x:+.1f}%)"


def tables(subs):
    L = ["# Benchmark results", "",
         "Generated by `taskrail-bench tables`; do not edit by hand (CI fails if it is stale). Classes are never pooled.",
         "Tokens are processed tokens (input incl. cache reads + output). Each cost column is a different thing and is never added to another: "
         "**ledger $** is list price x provider usage (not an invoice); **cash $** is only shown when a contributor supplied it. "
         "Success counts only runs whose result was verified by an independent check. Intervals are Wilson 95%.", ""]
    titles = {"controlled": "Controlled experiments (author-run, preregistered or fixed design)",
              "observational": "Observational production measurements",
              "replication": "Independent replications"}
    for cls in CLASSES:
        group = sorted((s for s in subs if s["evidence_class"] == cls and not s.get("demo")), key=lambda s: s["id"])
        L += [f"## {titles[cls]}", ""]
        if not group:
            L += ["_None yet._", ""]
        for s in group:
            L += _table_one(s)
    demos = sorted((s for s in subs if s.get("demo")), key=lambda s: s["id"])
    if demos:
        L += ["## Demonstrations (zero-cost, synthetic; not evidence of savings)", ""]
        for s in demos:
            L += _table_one(s)
    return "\n".join(L).rstrip() + "\n"


def _table_one(s):
    sm = s["summary"]
    kinds = [k for k in COST_KINDS if any(k in a.get("cost", {}) for a in sm["arms"].values())]
    L = [f"### {s['title']}  `{s['id']}`", "",
         f"Workload: {s['workload']['description']} Domain: {s['workload']['domain']}. Model: {s['environment']['worker_model']}."
         + (f" Replicates `{s['replicates']}`." if s.get("replicates") else ""), ""]
    head = ["arm", "runs", "verified success", "tokens/run", "tokens/verified success"]
    for k in kinds:
        head.append(f"{COST_LABEL[k]} / verified success")
    L += ["| " + " | ".join(head) + " |", "|" + "|".join(["---"] * len(head)) + "|"]
    base = s["baseline_arm"]
    for a in s["arms"]:
        x = sm["arms"].get(a["id"])
        if not x:
            continue
        vb = sm["versus_baseline"].get(a["id"], {})
        row = [a["id"] + (" (baseline)" if a["id"] == base and a["id"] != "baseline" else ""), str(x["runs"]),
               f"{x['verified_successes']}/{x['runs']} ({x['success_ci95'][0]*100:.0f}-{x['success_ci95'][1]*100:.0f}%)",
               f"{x['tokens_per_run']:,.0f}{_pc(vb.get('tokens_per_run_change_pct'))}",
               "-" if x["tokens_per_verified_success"] is None else f"{x['tokens_per_verified_success']:,.0f}"
               + _pc(vb.get("tokens_per_verified_success_change_pct"))]
        for k in kinds:
            c = x.get("cost", {}).get(k)
            ch = vb.get("cost_change", {}).get(k, {}).get("per_verified_success_change_pct")
            row.append("-" if not c else f"{_fmt_money(c['per_verified_success'], k)} [{c['quality']}]{_pc(ch)}")
        L.append("| " + " | ".join(row) + " |")
    for a, d in sm["versus_baseline"].items():
        L.append("")
        pd = d.get("paired")
        if pd:
            tk = pd.get("tokens_per_run_change_pct_ci95")
            L.append(f"Quality, {a} vs baseline (paired, {pd['pairs']} pairs): success delta {pd['success_delta']*100:+.1f} points, 95% CI "
                     f"[{pd['success_delta_ci95'][0]*100:+.1f}, {pd['success_delta_ci95'][1]*100:+.1f}]; {d['quality_reading']}."
                     + (f" Tokens per run {d['tokens_per_run_change_pct']:+.1f}% (paired bootstrap 95% CI [{tk[0]:+.1f}, {tk[1]:+.1f}])." if tk else ""))
        else:
            L.append(f"Quality, {a} vs baseline (unpaired): success delta {d['success_rate_delta']*100:+.1f} points; {d['quality_reading']}.")
    if s.get("notes"):
        L += ["", f"Notes: {s['notes']}"]
    L.append("")
    return L


# ------------------------------------------------------------------------------------------------------------------ building submissions
def finalize(sub):
    sub = sanitize(sub)
    sub["summary"] = summarize(sub)
    return sub


def _portable_command(cmd):
    """Reduce an absolute interpreter path at the start of a command to its bare name, so the receipt hash does not depend on where Python lives."""
    m = re.match(r'^\s*(?:"([^"]+)"|(\S+))(.*)$', cmd, re.S)
    if not m:
        return cmd
    exe = m.group(1) or m.group(2)
    if "/" in exe or "\\" in exe:
        name = re.split(r"[\\/]", exe)[-1]
        name = re.sub(r"(?i)\.exe$", "", name)
        name = re.sub(r"^(python)[0-9.]*$", r"\1", name)
        return name + m.group(3)
    return cmd


def run_from_proof(proof_path, *, run_id, task, arm, tokens=None, token_quality="reported", costs=None, calls=None, human_review_minutes=None,
                   outcome=None, latency_s=None, block=None):
    """One run record from a TaskRail `proof.json`: the acceptance checks TaskRail itself ran are the verification receipt."""
    p = json.loads(pathlib.Path(proof_path).read_text(encoding="utf-8"))
    checks = p.get("acceptance_checks") or []
    ok = bool(checks) and all(c.get("status") == "pass" and c.get("return_code") == 0 for c in checks)
    out = []
    for c in checks:
        for k in ("stdout_path", "stderr_path"):
            f = c.get(k)
            out.append(pathlib.Path(f).read_text(encoding="utf-8", errors="replace") if f and pathlib.Path(f).exists() else "")
    root = pathlib.Path(proof_path).resolve().parents[3] if len(pathlib.Path(proof_path).resolve().parents) > 3 else None
    if root is not None:  # hash output with the project directory abstracted away so the receipt is reproducible across machines
        out = [sanitize_text(o.replace(str(root), "<work>").replace(str(root).replace("\\", "/"), "<work>")) for o in out]
    last = (p.get("artifacts") or {}).get("last_run") or {}
    tk = tokens if tokens is not None else last.get("tokens")
    if isinstance(tk, dict):
        tk = tk.get("total") or tk.get("processed")
    run = {"run_id": run_id, "task": task, "arm": arm, "success": ok,
           "verification": {"method": "acceptance_check" if checks else "none", "verified": ok,
                            "receipt": {"check_sha256": sha256_text("\n".join(_portable_command(c.get("command", "")) for c in checks)),
                                        "exit_code": max([c.get("return_code") or 0 for c in checks] or [0]),
                                        "output_sha256": sha256_text("\n".join(out))}} if checks else {"method": "none", "verified": False},
           "tokens": {"processed": int(tk or 0), "quality": token_quality if tk else "unavailable"}}
    if calls is not None: run["calls"] = int(calls)
    if latency_s is not None: run["latency_s"] = float(latency_s)
    if costs: run["cost"] = costs
    if human_review_minutes is not None: run["human_review_minutes"] = float(human_review_minutes)
    if outcome: run["outcome"] = outcome
    if block is not None: run["block"] = int(block)
    return run


def build_submission(runs, *, sid, evidence_class, title, workload, environment, arms, baseline_arm, created, replicates=None, demo=False,
                     notes=None, contributor=None):
    sub = {"schema": SCHEMA_ID, "id": sid, "evidence_class": evidence_class, "title": title, "created": created,
           "workload": dict(workload, sanitized=True), "environment": environment, "arms": arms, "baseline_arm": baseline_arm, "runs": runs}
    if replicates: sub["replicates"] = replicates
    if demo: sub["demo"] = True
    if notes: sub["notes"] = notes
    if contributor: sub["contributor"] = contributor
    return finalize(sub)


# ------------------------------------------------------------------------------------------------------------------------------------ CLI
def _load(path):
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


def find_submissions(root):
    return sorted(pathlib.Path(root).rglob("benchmark.json"))


def cmd_validate(a):
    files = [pathlib.Path(p) for p in a.paths] if a.paths else find_submissions(a.root)
    subs = {}
    bad = 0
    for f in files:
        try:
            subs[f] = _load(f)
        except Exception as e:  # noqa: BLE001
            print(f"FAIL {f}: unreadable JSON ({e})")
            bad += 1
    ids = {s.get("id") for s in subs.values() if isinstance(s, dict)}
    for f, s in subs.items():
        errs = validate_submission(s, ids)
        folder = f.parent.parent.name if f.parent.parent != f.parent else ""
        if not errs and a.root and f.is_relative_to(pathlib.Path(a.root)) and s["evidence_class"] != {"controlled": "controlled", "observational": "observational", "replications": "replication"}.get(folder, s["evidence_class"]):
            errs.append(f"evidence_class {s['evidence_class']!r} does not match its folder {folder!r}")
        if errs:
            bad += 1
            print(f"FAIL {f}")
            for e in errs[:20]:
                print("   ", e)
        else:
            print(f"ok   {f}  ({len(s['runs'])} runs, {s['evidence_class']})")
    print(f"{len(files) - bad}/{len(files)} valid")
    return 1 if bad else 0


def cmd_summarize(a):
    s = _load(a.file)
    sm = summarize(s)
    if a.write:
        s["summary"] = sm
        pathlib.Path(a.file).write_text(json.dumps(s, indent=1, sort_keys=False) + "\n", encoding="utf-8")
        print(f"summary written to {a.file}")
    else:
        print(json.dumps(sm, indent=1))
    return 0


def cmd_tables(a):
    subs = [_load(f) for f in find_submissions(a.root)]
    text = tables(subs)
    out = pathlib.Path(a.out)
    if a.check:
        cur = out.read_text(encoding="utf-8") if out.exists() else ""
        if cur.replace("\r\n", "\n") != text:
            print(f"FAIL {out} is stale; run: taskrail-bench tables")
            return 1
        print(f"ok   {out} is up to date ({len(subs)} submissions)")
        return 0
    out.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {out} ({len(subs)} submissions)")
    return 0


def _money(v, q):
    return None if v is None else {"value": float(v), "quality": q}


def cmd_record(a):
    costs = {}
    for kind in ("cash_usd", "ledger_usd", "api_equivalent_usd", "free_credit_usd", "compute_usd"):
        v = getattr(a, kind)
        if v is not None:
            costs[kind] = _money(v, a.cost_quality)
    if a.subscription_tokens is not None:
        costs["subscription_tokens"] = {"value": int(a.subscription_tokens), "quality": a.cost_quality}
    proof = a.proof or str(next(pathlib.Path(a.dir).glob(".taskrail/task-artifacts/*/proof.json"), ""))
    if not proof or not pathlib.Path(proof).exists():
        print("no proof.json found: run `taskrail proof --check-acceptance --strict` first", file=sys.stderr)
        return 2
    run = run_from_proof(proof, run_id=a.run_id, task=a.task, arm=a.arm, tokens=a.tokens, token_quality=a.token_quality, costs=costs or None,
                         calls=a.calls, human_review_minutes=a.human_review_minutes, outcome=a.outcome, latency_s=a.latency_s, block=a.block)
    pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "a", encoding="utf-8", newline="\n") as f:
        f.write(canonical(sanitize(run)) + "\n")
    print(f"recorded {a.run_id}: success={run['success']} -> {a.out}")
    return 0


def cmd_export(a):
    runs = [json.loads(l) for l in pathlib.Path(a.runs).read_text(encoding="utf-8").splitlines() if l.strip()]
    arms = []
    for spec in a.arm:
        i, _, d = spec.partition("=")
        arms.append({"id": i, "description": d or i})
    sub = build_submission(runs, sid=a.id, evidence_class=a.evidence_class, title=a.title,
                           workload={"description": a.workload, "domain": a.domain, "tasks": len({r["task"] for r in runs})},
                           environment={"worker_model": a.model, "taskrail_version": _version()}, arms=arms, baseline_arm=a.baseline,
                           created=a.created, replicates=a.replicates, demo=a.demo, notes=a.notes, contributor=a.contributor)
    if a.margin:
        sub["noninferiority_margin"] = a.margin
        sub["summary"] = summarize(sub)
    errs = validate_submission(sub, None if sub["evidence_class"] != "replication" else {sub.get("replicates")})
    if errs:
        print("submission is not valid:", *errs[:20], sep="\n  ")
        return 1
    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(sub, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {out}: {len(runs)} runs, sanitized, summary computed, valid")
    return 0


def _version():
    from . import __version__  # the package constant, so an installed and a plain-checkout run agree
    return __version__


def main(argv=None):
    ap = argparse.ArgumentParser(prog="taskrail-bench", description="Proof Lab: benchmark baseline vs TaskRail and prepare a contribution.")
    sp = ap.add_subparsers(dest="cmd", required=True)
    v = sp.add_parser("validate", help="schema + semantic + privacy validation of submissions (deterministic; this is what CI runs)")
    v.add_argument("paths", nargs="*")
    v.add_argument("--root", default="benchmarks/submissions")
    v.set_defaults(fn=cmd_validate)
    s = sp.add_parser("summarize", help="recompute the summary (savings and quality) for one submission")
    s.add_argument("file")
    s.add_argument("--write", action="store_true")
    s.set_defaults(fn=cmd_summarize)
    t = sp.add_parser("tables", help="generate benchmarks/RESULTS.md from all submissions")
    t.add_argument("--root", default="benchmarks/submissions")
    t.add_argument("--out", default="benchmarks/RESULTS.md")
    t.add_argument("--check", action="store_true")
    t.set_defaults(fn=cmd_tables)
    r = sp.add_parser("record", help="append one run record built from this directory's TaskRail proof.json (the acceptance receipt)")
    r.add_argument("--run-id", required=True)
    r.add_argument("--task", required=True)
    r.add_argument("--arm", required=True)
    r.add_argument("--out", default="runs.jsonl")
    r.add_argument("--dir", default=".")
    r.add_argument("--proof")
    r.add_argument("--tokens", type=int, help="processed tokens (input incl. cache reads + output)")
    r.add_argument("--token-quality", choices=QUALITY, default="reported")
    r.add_argument("--block", type=int, help="repeat index; give BOTH arms the same block for the same task so the runs are paired")
    r.add_argument("--calls", type=int)
    r.add_argument("--latency-s", type=float)
    r.add_argument("--human-review-minutes", type=float)
    r.add_argument("--outcome", choices=("verified", "false_positive", "rejected", "inconclusive"))
    r.add_argument("--cost-quality", choices=QUALITY, default="reported")
    for k in ("cash_usd", "ledger_usd", "api_equivalent_usd", "free_credit_usd", "compute_usd"):
        r.add_argument("--" + k.replace("_", "-"), dest=k, type=float)
    r.add_argument("--subscription-tokens", type=int)
    r.set_defaults(fn=cmd_record)
    e = sp.add_parser("export", help="build a sanitized, validated submission from a runs.jsonl")
    e.add_argument("runs")
    e.add_argument("--id", required=True)
    e.add_argument("--evidence-class", choices=CLASSES, required=True)
    e.add_argument("--title", required=True)
    e.add_argument("--workload", required=True, help="one-sentence sanitized description")
    e.add_argument("--domain", choices=("coding", "security", "science", "model-vetting", "other"), default="coding")
    e.add_argument("--model", required=True)
    e.add_argument("--arm", action="append", required=True, help="ID=description (repeat; first arm named in --baseline is the baseline)")
    e.add_argument("--baseline", required=True)
    e.add_argument("--created", required=True, help="YYYY-MM-DD")
    e.add_argument("--replicates")
    e.add_argument("--demo", action="store_true", help="mark as a synthetic demonstration (listed apart from evidence)")
    e.add_argument("--margin", type=float, help="pre-declared non-inferiority margin on the success rate (e.g. 0.1); paired CI is then tested against it")
    e.add_argument("--notes")
    e.add_argument("--contributor")
    e.add_argument("--out", required=True)
    e.set_defaults(fn=cmd_export)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
