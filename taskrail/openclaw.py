"""OpenClaw / ContextClaw adapter: a thin, optional, READ-ONLY usage source for the resource ledger.

Why only this. OpenClaw already enforces budgets through several community plugins, and ContextClaw already keeps a per-call ledger. TaskRail does not
duplicate either. What TaskRail adds is (a) acceptance checks and proof gates, reached by registering `taskrail-mcp` as an MCP server in OpenClaw
(see docs/OPENCLAW.md), and (b) one cross-runtime resource report. This module covers (b): it reads ContextClaw ledger lines and turns the RECEIPTS
(actual provider usage) into resource-ledger usage rows. Estimates are never counted. The source file is never modified, written to or locked, and
nothing here imports or calls OpenClaw. Credentials are not read (receipts contain none).

Known limit: a call that OpenClaw routed through a provider CLI may also appear in that CLI's own transcript (ingest_claude / ingest_codex). The two
are not deduplicated automatically; ingest only one of them for the same account, or keep them in separate accounts.
"""
from __future__ import annotations

import hashlib, json, pathlib

from .resources import ref_value, usage_row

# provider ids whose receipts carry no billed amount because the call rode a logged-in CLI or subscription session
_SUBSCRIPTION_PROVIDERS = {"claude-cli", "openai-codex", "codex", "gemini-cli"}


def read_jsonl(path):
    rows, bad = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                bad.append(i)
                continue
            (rows if isinstance(r, dict) else bad).append(r if isinstance(r, dict) else i)
    return rows, bad


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 and v == v else None


def ingest_contextclaw(cfg, prices, path, account_prefix="openclaw"):
    """ContextClaw v2 ledger -> usage rows. Returns (rows, bad_line_indexes). Only `event == "receipt"` with `actualUsageStatus == "available"`."""
    rows_in, bad = read_jsonl(path)
    tag = hashlib.sha1(str(pathlib.Path(path).resolve()).encode()).hexdigest()[:8]
    out = []
    for i, r in enumerate(rows_in):
        if r.get("event") != "receipt" or r.get("actualUsageStatus") != "available":
            continue
        provider = str(r.get("provider") or "unknown")
        acct = f"{account_prefix}_{provider}".replace("/", "_")
        a = cfg["accounts"].get(acct, {})
        billed = _num(r.get("actualCostUsd"))
        mech = a.get("mechanism") or ("subscription" if provider in _SUBSCRIPTION_PROVIDERS else "metered" if billed else "unknown")
        t = {"in": _int(r.get("actualInputTokens")), "out": _int(r.get("actualOutputTokens")),
             "cr": _int(r.get("actualCacheReadTokens")), "cw": _int(r.get("actualCacheWriteTokens"))}
        ref = _num(r.get("apiEquivalentUsd"))
        ref_q = "reported"
        if ref is None:
            ref = ref_value(prices, r.get("model"), t)
            ref_q = "calculated" if ref is not None else "unavailable"
        out.append(usage_row(source="contextclaw", native=f"{tag}:{r.get('id') or i}", ts=r.get("timestamp") or "1970-01-01", account=acct,
                             model=r.get("model"), tokens=t, mechanism=mech, provider=provider, family="contextclaw", session=str(r.get("sessionKey") or ""),
                             parent=str(r.get("parentSessionKey") or ""), run=str(r.get("runId") or ""), project=str(r.get("projectId") or ""), via="openclaw",
                             usd_metered=(billed if mech == "metered" else 0.0 if mech in ("subscription", "free") else None), ref_usd=ref,
                             q={"tokens": "observed", "usd_metered": "reported" if billed is not None else "unavailable", "ref_usd": ref_q}))
    return out, bad
