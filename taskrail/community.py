"""Community aggregation of optional TaskRail savings reports: the logic a reporting server would run, implemented as a
local, file-backed module so it can be tested and previewed without deploying anything. Standard library only.

Counting rules (see docs/impact/METHODOLOGY.md):
  * Unique economic activity is counted once, by receipt_id. A weekly and a monthly report carrying the same receipts,
    a retry, a re-import on a second machine or a regenerated report add nothing.
  * A newer revision of a receipt supersedes the older one; a withdrawal removes it. Totals can go down.
  * A receipt claimed by a different reporting identity with different numbers is a conflict: the first stays counted,
    the conflict is flagged, nothing is added twice.
  * Manual aggregates without receipts never enter the headline; overlapping manual periods from one identity are flagged
    as ambiguous and the later one is excluded.
  * Changes to an identity's records require the hash of its secret registered with its first report.
  * Implausible submissions (net above ANOMALY_USD_PER_DAY per day) are held for review, not counted.
"""
from __future__ import annotations

import datetime as dt, hashlib, json, math, pathlib

from .impact import CLASSES, MONEY, SCHEMA, _atomic_write

ANOMALY_USD_PER_DAY = 5_000.0
RATE_LIMIT_PER_DAY = 20
# cadence-aware retention: days since the end of the last covered period
STALE_AFTER = {"weekly": 14, "monthly": 45, "once": 30, "manual": 30}
INACTIVE_AFTER = {"weekly": 35, "monthly": 75, "once": 60, "manual": 60}
TARGET_USD, TARGET_DATE = 200_000_000.0, dt.date(2030, 12, 31)
HEADLINE_CLASSES = ("verified", "estimated")  # receipt-backed only; manual is shown separately (owner decision, documented)


class Rejected(Exception):
    pass


def _h(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


class Store:
    def __init__(self, path):
        self.path = pathlib.Path(path)
        d = {}
        if self.path.exists():
            d = json.loads(self.path.read_text(encoding="utf-8"))
        self.ids = d.get("ids", {})            # identity -> {auth, cadence, last_end, installs, org}
        self.reports = d.get("reports", {})    # report_id -> {revision, hash}
        self.receipts = d.get("receipts", {})  # receipt_id -> {owner, revision, item, withdrawn}
        self.manual = d.get("manual", [])      # [{owner, period, net_usd, money, counted, flag}]
        self.flags = d.get("flags", [])
        self.held = d.get("held", [])
        self.daily = d.get("daily", {})        # identity|date -> count (rate limit)
        self.snapshots = d.get("snapshots", [])

    def save(self):
        _atomic_write(self.path, json.dumps({k: getattr(self, k) for k in
                                             ("ids", "reports", "receipts", "manual", "flags", "held", "daily", "snapshots")}, indent=1))

    # ------------------------------------------------------------ ingestion
    def ingest(self, rep, today=None):
        today = (today or dt.datetime.now(dt.timezone.utc).date()).isoformat()
        self._validate(rep)
        ident = rep.get("org_id") or rep.get("reporter_id") or rep["installation_id"]
        rec = self.ids.get(ident)
        if rec and rec["auth"] != rep["auth"]:
            raise Rejected("authentication failed for this reporting identity")
        prev = self.reports.get(rep["report_id"])
        h = _h({k: v for k, v in rep.items() if k != "auth"})
        if prev:
            if prev["revision"] == rep["revision"]:
                if prev["hash"] == h:
                    return {"ok": True, "duplicate": True, "report_id": rep["report_id"]}  # retry / replay: idempotent
                raise Rejected("same report revision with different content (replay or tampering)")
            if rep["revision"] < prev["revision"]:
                raise Rejected("stale revision")
        key = f"{ident}|{today}"
        if self.daily.get(key, 0) >= RATE_LIMIT_PER_DAY:
            raise Rejected("rate limit")
        self.daily[key] = self.daily.get(key, 0) + 1
        if not rec:
            rec = self.ids[ident] = {"auth": rep["auth"], "cadence": rep.get("cadence", "once"), "last_end": None,
                                     "installs": [], "first": rep["period"][0], "org": rep.get("org_id")}
        if rep["installation_id"] not in rec["installs"]:
            rec["installs"].append(rep["installation_id"])
        rec["cadence"] = rep.get("cadence") or rec["cadence"]
        added = 0
        for it in rep["items"]:
            days = max(1, (dt.date.fromisoformat(it["period"][1]) - dt.date.fromisoformat(it["period"][0])).days)
            if it["net_usd"] / days > ANOMALY_USD_PER_DAY:
                self.held.append({"identity": ident, "receipt_id": it["receipt_id"], "net_usd": it["net_usd"], "reason": "anomalous size"})
                continue
            cur = self.receipts.get(it["receipt_id"])
            if cur and cur["owner"] != ident:
                if _h(cur["item"] | {"revision": 0}) == _h(it | {"revision": 0}):
                    continue  # the same receipt seen from another identity (e.g. an org and its member): count once
                self.flags.append({"type": "conflict", "receipt_id": it["receipt_id"], "identities": [cur["owner"], ident]})
                continue
            if cur and it["revision"] < cur["revision"]:
                continue
            self.receipts[it["receipt_id"]] = {"owner": ident, "revision": it["revision"], "item": it, "withdrawn": False}
            added += 1
        for w in rep.get("withdrawn", []):
            cur = self.receipts.get(w)
            if cur and cur["owner"] == ident:
                cur["withdrawn"] = True
        if rep.get("manual"):
            m = rep["manual"]
            flag = None
            for o in self.manual:
                if o["owner"] == ident and o["counted"] and m["period"][0] < o["period"][1] and o["period"][0] < m["period"][1]:
                    flag = "ambiguous overlap with an earlier manual report from this identity"
            self.manual.append({"owner": ident, "period": m["period"], "net_usd": m["net_usd"], "money": m["money"],
                                "counted": flag is None, "flag": flag})
            if flag:
                self.flags.append({"type": "manual_overlap", "identity": ident, "period": m["period"]})
        if not rec["last_end"] or rep["period"][1] > rec["last_end"]:
            rec["last_end"] = rep["period"][1]
        self.reports[rep["report_id"]] = {"revision": rep["revision"], "hash": h}
        self.save()
        return {"ok": True, "report_id": rep["report_id"], "receipts_added": added}

    def delete_identity(self, ident, auth):
        rec = self.ids.get(ident)
        if not rec or rec["auth"] != auth:
            raise Rejected("authentication failed")
        for r in self.receipts.values():
            if r["owner"] == ident:
                r["withdrawn"] = True
        for m in self.manual:
            if m["owner"] == ident:
                m["counted"], m["flag"] = False, "deleted by user"
        rec["deleted"] = True
        self.save()

    def _validate(self, rep):
        if rep.get("schema") != SCHEMA:
            raise Rejected("unknown schema")
        for k in ("report_id", "revision", "installation_id", "auth", "period", "items"):
            if k not in rep:
                raise Rejected(f"missing {k}")
        for it in rep["items"]:
            if it.get("class") not in CLASSES or it.get("money") not in MONEY or it["class"] == "manual":
                raise Rejected("bad item class or money kind")
            if abs(it["baseline_usd"] - it["actual_usd"] - it["overhead_usd"] - it["net_usd"]) > 0.01:
                raise Rejected("net does not equal baseline - actual - overhead")

    # ------------------------------------------------------------ metrics
    def live_items(self):
        return [r["item"] | {"owner": r["owner"]} for r in self.receipts.values() if not r["withdrawn"]
                and not self.ids.get(r["owner"], {}).get("deleted")]

    def status(self, ident, today):
        rec = self.ids[ident]
        if rec.get("deleted"):
            return "deleted"
        gap = (today - dt.date.fromisoformat(rec["last_end"])).days if rec.get("last_end") else 10 ** 6
        c = rec.get("cadence", "once")
        return "active" if gap <= STALE_AFTER.get(c, 30) else "stale" if gap <= INACTIVE_AFTER.get(c, 60) else "inactive"

    def metrics(self, today=None):
        today = today or dt.datetime.now(dt.timezone.utc).date()
        items = self.live_items()
        cum = {}
        for it in items:
            k = f"{it['class']}/{it['money']}"
            cum[k] = cum.get(k, 0.0) + it["net_usd"]
        manual = sum(m["net_usd"] for m in self.manual if m["counted"])

        def window(days):
            w0 = today - dt.timedelta(days=days)
            tot = 0.0
            for it in items:
                if it["class"] not in HEADLINE_CLASSES:
                    continue
                p0, p1 = dt.date.fromisoformat(it["period"][0]), dt.date.fromisoformat(it["period"][1])
                ov = max(0, (min(p1, today) - max(p0, w0)).days)
                tot += it["net_usd"] * ov / max(1, (p1 - p0).days)
            return tot
        active = [i for i in self.ids if self.status(i, today) == "active"]
        asrr = 0.0
        for ident in active:  # each active identity annualized over its own covered days in the trailing 90 days
            mine = [it for it in items if it["owner"] == ident and it["class"] in HEADLINE_CLASSES]
            if not mine:
                continue
            first = min(dt.date.fromisoformat(it["period"][0]) for it in mine)
            w0 = max(today - dt.timedelta(days=90), first)
            last = max(dt.date.fromisoformat(it["period"][1]) for it in mine)
            cov = max(1, (min(last, today) - w0).days)
            net = sum(it["net_usd"] * max(0, (min(dt.date.fromisoformat(it["period"][1]), last) - max(dt.date.fromisoformat(it["period"][0]), w0)).days)
                      / max(1, (dt.date.fromisoformat(it["period"][1]) - dt.date.fromisoformat(it["period"][0])).days) for it in mine)
            asrr += net / cov * 365
        headline = sum(v for k, v in cum.items() if k.split("/")[0] in HEADLINE_CLASSES and k.split("/")[1] in ("actual", "modeled"))
        installs = sorted({i for r in self.ids.values() if not r.get("deleted") for i in r["installs"]})
        return {"as_of": today.isoformat(), "cumulative_by_kind": cum, "headline_usd": headline,
                "headline_actual_usd": sum(v for k, v in cum.items() if k.split("/")[0] in HEADLINE_CLASSES and k.endswith("/actual")),
                "headline_modeled_usd": sum(v for k, v in cum.items() if k.split("/")[0] in HEADLINE_CLASSES and k.endswith("/modeled")),
                "subscription_usd": sum(v for k, v in cum.items() if k.split("/")[0] in HEADLINE_CLASSES and k.endswith("/subscription")),
                "manual_unverified_usd": manual, "weekly_usd": window(7), "monthly_usd": window(30), "active_asrr_usd": asrr,
                "reporting_installations": len(installs), "active_identities": len(active),
                "stale_identities": sum(1 for i in self.ids if self.status(i, today) == "stale"),
                "inactive_identities": sum(1 for i in self.ids if self.status(i, today) == "inactive"),
                "retention": (len(active) / max(1, sum(1 for r in self.ids.values() if not r.get("deleted")))),
                "savings_per_active_identity_asrr": asrr / max(1, len(active)),
                "flags": len(self.flags), "held_for_review": len(self.held),
                "target_usd": TARGET_USD, "progress": headline / TARGET_USD}

    def forecast(self, today=None, store_snapshot=True, target_usd=None, target_date=None):
        """Three scenarios. ASRR grows at a monthly rate that decays toward zero (adoption saturation); inference prices fall,
        which shrinks dollar savings per unit of work. No indefinite exponential growth. Snapshots are kept for later scoring."""
        today = today or dt.datetime.now(dt.timezone.utc).date()
        tusd, tdate = target_usd or TARGET_USD, target_date or TARGET_DATE  # the deadline and amount are configurable
        m = self.metrics(today)
        m["target_usd"], m["target_date"], m["progress"] = tusd, tdate.isoformat(), m["headline_usd"] / tusd
        scen = {"conservative": dict(growth=0.02, halflife_months=12, price_decline=0.25),
                "base": dict(growth=0.08, halflife_months=18, price_decline=0.15),
                "aggressive": dict(growth=0.20, halflife_months=24, price_decline=0.10)}
        months = (tdate.year - today.year) * 12 + tdate.month - today.month
        out = {}
        for name, s in scen.items():
            cum, rate, hit = m["headline_usd"], m["active_asrr_usd"], None
            for k in range(1, months + 1):
                g = s["growth"] * 0.5 ** (k / s["halflife_months"])
                rate *= (1 + g) * (1 - s["price_decline"]) ** (1 / 12)
                cum += rate / 12
                if hit is None and cum >= tusd:
                    hit = (today.replace(day=1) + dt.timedelta(days=31 * k)).isoformat()[:7]
            need = (tusd - m["headline_usd"]) / max(1, months / 12)
            out[name] = {"assumptions": s, "projected_annual_rate_2030": rate, "projected_cumulative_2030": cum,
                         "target_reached": hit or "not by 2030", "required_avg_annual_savings_from_now": need,
                         "required_rate_multiple": (need / m["active_asrr_usd"]) if m["active_asrr_usd"] > 0 else math.inf}
        snap = {"as_of": today.isoformat(), "headline_usd": m["headline_usd"], "active_asrr_usd": m["active_asrr_usd"],
                "scenarios": {k: {"cumulative_2030": v["projected_cumulative_2030"], "target": v["target_reached"]} for k, v in out.items()}}
        if store_snapshot and not any(x["as_of"] == snap["as_of"] for x in self.snapshots):
            self.snapshots.append(snap)
            self.save()
        return {"metrics": m, "scenarios": out, "history": self.snapshots}


def money(x):
    if x == math.inf:
        return "n/a (no active run rate)"
    sign = "-" if x < 0 else ""
    return f"{sign}${abs(x):,.0f}" if abs(x) >= 100 else f"{sign}${abs(x):,.2f}"


def readme_summary(fc):
    m = fc["metrics"]
    L = ["## Estimated computational impact: Road to $200 million", "",
         f"_As of {m['as_of']} (UTC). Observed values are from opt-in reports; projections are labelled. A target, not a result._", "",
         "| Observed | Value |", "|---|---:|",
         f"| Reported net savings, receipt-backed: actual money plus API list-price equivalent (headline) | {money(m['headline_usd'])} ({m['progress']:.6%} of $200M) |",
         f"| of which actual money | {money(m['headline_actual_usd'])} |",
         f"| of which API list-price equivalent (modeled) | {money(m['headline_modeled_usd'])} |",
         f"| Subscription quota savings at list price (not in headline) | {money(m.get('subscription_usd', 0))} |",
         f"| Self-reported, unverified (not in headline) | {money(m['manual_unverified_usd'])} |",
         f"| Last 7 days / last 30 days | {money(m['weekly_usd'])} / {money(m['monthly_usd'])} |",
         f"| Active annualized savings run rate (ASRR) | {money(m['active_asrr_usd'])} per year |",
         f"| Reporting installations / active identities | {m['reporting_installations']} / {m['active_identities']} |", "",
         "| Projection to 2030 | Cumulative by 2030 | Target reached |", "|---|---:|---|"]
    for k, v in fc["scenarios"].items():
        L.append(f"| {k} | {money(v['projected_cumulative_2030'])} | {v['target_reached']} |")
    L += ["", "Installations are not unique people. Reports are self-reported; schema checks are not independent verification. "
          "Methodology: docs/impact/METHODOLOGY.md."]
    return "\n".join(L)


def dashboard_html(fc):
    """Static, dependency-free preview page (inline SVG chart). Local only; not deployed."""
    m = fc["metrics"]
    TDATE, TUSD = dt.date.fromisoformat(m.get("target_date", TARGET_DATE.isoformat())), m.get("target_usd", TARGET_USD)
    hist = fc["history"] or [{"as_of": m["as_of"], "headline_usd": m["headline_usd"], "active_asrr_usd": m["active_asrr_usd"]}]
    W, H, P = 640, 220, 40
    t0 = dt.date.fromisoformat(hist[0]["as_of"])
    span = max(1, (TDATE - t0).days)

    def x(d):
        return P + (W - 2 * P) * ((dt.date.fromisoformat(d) - t0).days / span)

    ymax = TUSD

    def y(v):
        return H - P - (H - 2 * P) * min(1.0, max(0.0, v / ymax))
    obs = " ".join(f"{x(h['as_of']):.1f},{y(h['headline_usd']):.1f}" for h in hist)
    base = fc["scenarios"]["base"]
    proj = f"{x(m['as_of']):.1f},{y(m['headline_usd']):.1f} {x(TDATE.isoformat()):.1f},{y(base['projected_cumulative_2030']):.1f}"
    tgt = f"{x(t0.isoformat()):.1f},{y(0):.1f} {x(TDATE.isoformat()):.1f},{y(TUSD):.1f}"
    rows = "".join(f"<tr><td>{k}</td><td>{money(v['projected_cumulative_2030'])}</td><td>{v['target_reached']}</td></tr>" for k, v in fc["scenarios"].items())
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Road to $200 million (preview)</title>
<style>body{{font:15px system-ui,sans-serif;max-width:760px;margin:2em auto;color:#222}}td,th{{padding:4px 10px;text-align:left}}
.big{{font-size:2em;font-weight:600}}.note{{color:#666;font-size:13px}}
@media (prefers-color-scheme: dark){{body{{background:#111;color:#ddd}}.note{{color:#999}}polyline[stroke="#1f4e8c"]{{stroke:#8fb3e8}}text{{fill:#ddd}}}}</style></head><body>
<h1>Road to $200 million</h1><p class="note">Preview generated locally {m['as_of']} UTC. Not published. A target, not a result.</p>
<p class="big">{money(m['headline_usd'])}</p><p>reported net savings, receipt-backed ({m['progress']:.6%} of target):
actual money {money(m['headline_actual_usd'])}, API list-price equivalent {money(m['headline_modeled_usd'])}.
Self-reported, unverified: {money(m['manual_unverified_usd'])} (not counted).</p>
<table><tr><th>Last 7 days</th><td>{money(m['weekly_usd'])}</td></tr><tr><th>Last 30 days</th><td>{money(m['monthly_usd'])}</td></tr>
<tr><th>Active run rate (ASRR)</th><td>{money(m['active_asrr_usd'])} / year</td></tr>
<tr><th>Reporting installations</th><td>{m['reporting_installations']} (not unique people)</td></tr></table>
<svg width="{W}" height="{H}" role="img" aria-label="cumulative savings, base projection and target line">
<polyline points="{tgt}" fill="none" stroke="#bbb" stroke-dasharray="4 4"/><polyline points="{proj}" fill="none" stroke="#7a9cc6" stroke-dasharray="2 3"/>
<polyline points="{obs}" fill="none" stroke="#1f4e8c" stroke-width="2"/>
<text x="{P}" y="{H - 8}" font-size="11">{t0.isoformat()}</text><text x="{W - P - 60}" y="{H - 8}" font-size="11">{TDATE.isoformat()}</text></svg>
<p class="note">Solid: observed. Dotted blue: base projection. Grey dashed: straight line to the target.</p>
<h2>Projections</h2><table><tr><th>Scenario</th><th>Cumulative by {TDATE.isoformat()}</th><th>Target reached</th></tr>{rows}</table>
<p class="note">Reports are optional and self-reported. Schema validation is not independent verification. Duplicate receipts,
retries and overlapping weekly/monthly reports are counted once; withdrawn and corrected receipts reduce totals.
Unlinked installations of one person cannot be detected. See METHODOLOGY.md.</p></body></html>"""


def founder_report(store, today=None, target_usd=None, target_date=None):
    """Weekly founder impact report, markdown, from the local community store. Deterministic: no model call, nothing sent."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    fc = store.forecast(today, store_snapshot=True, target_usd=target_usd, target_date=target_date)
    m = fc["metrics"]
    week_ago = today - dt.timedelta(days=7)
    prior = [x for x in store.snapshots if x["as_of"] <= week_ago.isoformat()]
    if prior:  # compare against what was reported then; late reports do not rewrite last week's figure
        net_new = f"{money(m['active_asrr_usd'] - prior[-1]['active_asrr_usd'])} (vs snapshot of {prior[-1]['as_of']})"
    else:
        net_new = "n/a (no snapshot from a week or more ago yet)"
    items = [r for r in store.receipts.values()]
    live = [r for r in items if not r["withdrawn"] and not store.ids.get(r["owner"], {}).get("deleted")]
    by_class = {}
    for r in live:
        k = f"{r['item']['class']}/{r['item']['money']}"
        by_class[k] = by_class.get(k, 0) + 1
    neg = [r["item"]["net_usd"] for r in live if r["item"]["net_usd"] < 0]
    corrected = sum(1 for r in items if r["revision"] > 1)
    withdrawn = sum(1 for r in items if r["withdrawn"])
    L = [f"# TaskRail weekly impact report, week ending {today.isoformat()} (UTC)", "",
         "Generated locally from opt-in reports. Nothing was sent or posted. Schema checks are not independent verification.", "",
         "## Savings (receipt-backed; headline = actual money + API list-price equivalent)", "",
         "| Measure | Value |", "|---|---:|",
         f"| Cumulative (headline) | {money(m['headline_usd'])} |",
         f"| of which actual money | {money(m['headline_actual_usd'])} |",
         f"| of which API list-price equivalent (modeled) | {money(m['headline_modeled_usd'])} |",
         f"| Subscription quota at list price (separate, not in headline) | {money(m.get('subscription_usd', 0))} |",
         f"| Self-reported, unverified (separate, not in headline) | {money(m['manual_unverified_usd'])} |",
         f"| Last 7 days | {money(m['weekly_usd'])} |", f"| Last 30 days | {money(m['monthly_usd'])} |",
         f"| ASRR (a run rate, not money saved) | {money(m['active_asrr_usd'])} per year |",
         f"| Net new ASRR this week | {net_new} |", "",
         "## Reporting base", "",
         f"- Reporting installations: {m['reporting_installations']} (not unique people); active identities {m['active_identities']}, "
         f"stale {m['stale_identities']}, inactive {m['inactive_identities']}; retention {m['retention']:.0%}.",
         "", "## Evidence quality", ""]
    L += [f"- {k}: {n} receipt(s)" for k, n in sorted(by_class.items())] or ["- no receipts yet"]
    L += [f"- Flags: {m['flags']}; held for review: {m['held_for_review']}.", "",
          "## Corrections and negative savings", "",
          f"- Corrected receipts (revision > 1): {corrected}; withdrawn: {withdrawn}.",
          f"- Negative-savings receipts: {len(neg)}, total {money(sum(neg))} (kept, never dropped).", "",
          f"## Forecast toward {money(fc['metrics']['target_usd'])} by {fc['metrics']['target_date']} (modeled, not a result)", "",
          "| Scenario | Cumulative by target date | Target reached | Required rate vs current ASRR |", "|---|---:|---|---:|"]
    for k, v in fc["scenarios"].items():
        mult = v["required_rate_multiple"]
        L.append(f"| {k} | {money(v['projected_cumulative_2030'])} | {v['target_reached']} | "
                 f"{'n/a' if mult == math.inf else f'{mult:,.0f}x'} |")
    L += ["", "Annualized figures are never added to cumulative savings. Methodology: docs/impact/METHODOLOGY.md."]
    return "\n".join(L)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m taskrail.community", description="Local community aggregation tools (no network).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("founder", help="weekly founder impact report (markdown) from a local store")
    f.add_argument("--store", required=True)
    f.add_argument("--out", help="write here instead of stdout")
    f.add_argument("--today", help="YYYY-MM-DD (UTC); default today")
    d = sub.add_parser("preview", help="write dashboard.html and README_summary.md from a local store")
    d.add_argument("--store", required=True)
    d.add_argument("--outdir", required=True)
    a = ap.parse_args(argv)
    st = Store(a.store)
    if a.cmd == "founder":
        md = founder_report(st, dt.date.fromisoformat(a.today) if a.today else None)
        if a.out:
            pathlib.Path(a.out).write_text(md + "\n", encoding="utf-8")
            print(f"wrote {a.out}")
        else:
            print(md)
        return 0
    fc = st.forecast()
    out = pathlib.Path(a.outdir); out.mkdir(parents=True, exist_ok=True)
    (out / "dashboard.html").write_text(dashboard_html(fc), encoding="utf-8")
    (out / "README_summary.md").write_text(readme_summary(fc) + "\n", encoding="utf-8")
    print(f"wrote {out / 'dashboard.html'} and README_summary.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
