"""`taskrail stats`, `taskrail report`, `taskrail optimize`, `taskrail help`: thin CLI over taskrail.impact and the
optional TaskRail Optimize script. No model calls; nothing is transmitted unless the user configured an endpoint AND chose
to share."""
from __future__ import annotations

import argparse, json, os, pathlib, subprocess, sys

from . import impact, redact

REGISTRY = pathlib.Path(__file__).with_name("data") / "capabilities.json"


def stats_main(argv):
    ap = argparse.ArgumentParser(prog="taskrail stats", description="Local resource use and savings (no network, no model calls).")
    ap.add_argument("--weekly", action="store_true", help="show this week only")
    ap.add_argument("--monthly", action="store_true", help="show this month only")
    ap.add_argument("--lifetime", action="store_true", help="show lifetime only")
    ap.add_argument("--cost", action="store_true", help="include the resource breakdown and receipt counts")
    ap.add_argument("--export", metavar="FILE", help="write all current receipts to a JSON file, redacted")
    ap.add_argument("--raw", action="store_true", help="with --export: do not redact (private backup or move)")
    ap.add_argument("--import-ledger", metavar="PATH", action="append", default=[], help="import a TaskRail spend ledger (idempotent); "
                    "remembered and re-imported automatically on later runs")
    ap.add_argument("--set-baseline", metavar="REDUCTION", type=float, help="ESTIMATED savings for managed-worker spend from a "
                    "reduction measured in a matched comparison, e.g. 0.45; needs --baseline-version")
    ap.add_argument("--baseline-version", default="")
    ap.add_argument("--clear-baseline", action="store_true")
    ap.add_argument("--share", action="store_true", help="preview an optional savings report (same as `taskrail report`)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.share:
        return report_main([])
    c = impact.config()
    for p in a.import_ledger:
        n = impact.ingest_ledger(p, warn=True)
        if not any(x["path"] == p for x in c.setdefault("ledgers", [])):
            c["ledgers"].append({"path": p, "boundary": "taskrail_worker", "money": "modeled"})
        print(f"imported {n} new receipts from {p}", file=sys.stderr)
    if a.set_baseline is not None:
        if not a.baseline_version or not 0 < a.set_baseline < 1:
            ap.error("--set-baseline needs a value between 0 and 1 and --baseline-version")
        c["baseline"] = {"reduction": a.set_baseline, "version": a.baseline_version, "boundary": "taskrail_worker", "money": "modeled"}
    if a.clear_baseline:
        c["baseline"] = None
    impact.save_config(c)
    impact.tick()
    res = impact.stats()
    if a.export:
        rows = list(impact.load_receipts().values())
        if a.raw:
            print(redact.RAW_WARNING, file=sys.stderr)
        else:  # the notice is a row without a receipt id, which readers of receipts skip
            rows = [*redact.redact(rows), {"kind": "redaction-notice", "redacted": True, "notice": redact.NOTICE}]
        pathlib.Path(a.export).write_text(json.dumps(rows, indent=1), encoding="utf-8")
        print(f"exported to {a.export}", file=sys.stderr)
    if a.json:
        print(json.dumps(res, default=str, indent=1))
        return 0
    if a.weekly or a.monthly or a.lifetime:
        for flag, key in ((a.weekly, "this_week"), (a.monthly, "this_month"), (a.lifetime, "lifetime")):
            if flag:
                print(f"{key.replace('_', ' ')}: {impact._fmt(res[key])}")
        return 0
    print(impact.render_stats(res, detail=a.cost))
    return 0


def report_main(argv):
    ap = argparse.ArgumentParser(prog="taskrail report", description="Optional savings report. Default: preview only, nothing sent.")
    ap.add_argument("--share", choices=["private", "once", "weekly", "monthly"],
                    help="private: keep everything local (default). once: build and send/queue this report now. "
                    "weekly/monthly: standing consent for automatic reports of complete periods")
    ap.add_argument("--yes", action="store_true", help="approve this report (needed for --share once)")
    ap.add_argument("--manual", nargs=4, metavar=("START", "END", "NET_USD", "MONEY"),
                    help="self-reported savings for [START, END) (YYYY-MM-DD), MONEY = actual|modeled|subscription; labelled manual")
    ap.add_argument("--method", default="", help="how the manual figure was estimated")
    ap.add_argument("--reporter", choices=["create", "show"], help="optional reporter identity that links installations")
    ap.add_argument("--restore-reporter", metavar="ID:SECRET", help="link this installation to an existing reporter identity")
    ap.add_argument("--exclude", action="append", default=[], help="leave a workflow category out of reports")
    ap.add_argument("--withdraw", metavar="RECEIPT_ID", help="withdraw one receipt (the next report sends the withdrawal)")
    a = ap.parse_args(argv)
    c = impact.config()
    if a.exclude:
        c["categories_excluded"] = sorted(set(c.get("categories_excluded", [])) | set(a.exclude))
        impact.save_config(c)
    if a.reporter or a.restore_reporter:
        r = impact.reporter(create=a.reporter == "create", restore=a.restore_reporter)
        print(f"reporter id: {r['id'] if r else 'none'}" + (f"\nkeep this secret to restore or delete it: {r['id']}:{r['secret']}"
                                                            if r and a.reporter == "create" else ""))
        return 0
    if a.withdraw:
        impact.withdraw(a.withdraw, "user withdrawal")
    if a.share in ("private", "weekly", "monthly"):
        impact.set_consent(a.share)
        print(f"sharing: {a.share}" + ("" if c.get("endpoint") else " (no reporting endpoint configured: reports stay in the local outbox)"))
        if a.share == "private":
            return 0
    impact.tick()
    manual = impact.manual_entry(*a.manual[:2], float(a.manual[2]), a.manual[3], a.method) if a.manual else None
    rep = impact.build_report("once", manual=manual)
    print(impact.preview(rep))
    if rep is None or a.share != "once":
        if rep is not None:
            print("\nPreview only. To send or queue it: taskrail report --share once --yes")
        return 0
    if not a.yes:
        print("\nNot sent: add --yes to approve this report.")
        return 1
    tr = impact.http_transport(c["endpoint"]) if c.get("endpoint") else None
    print(json.dumps(impact.submit(rep, tr), indent=1))
    return 0


def optimize_main(argv):
    """Runs the optional TaskRail Optimize assessment (read-only)."""
    # the installed package carries a byte-identical copy of the skill's script (checked by tests/test_skillpack_sync.py)
    cands = [pathlib.Path(__file__).resolve().parents[1] / "skills" / "taskrail-optimize" / "scripts" / "assess.py",
             pathlib.Path(__file__).with_name("data") / "optimize_assess.py"]
    for s in cands:
        if s.exists():
            # the script runs on its own; this lets it find the package it belongs to, for the shared redaction
            path = os.pathsep.join(x for x in (str(pathlib.Path(__file__).resolve().parents[1]), os.environ.get("PYTHONPATH")) if x)
            return subprocess.call([sys.executable, str(s), *(argv or ["--discover", "--period", "7d"])], env={**os.environ, "PYTHONPATH": path})
    print("TaskRail Optimize script not found. Install the skill: see skills/taskrail-optimize/README.md", file=sys.stderr)
    return 2


def help_main(argv):
    from . import __version__
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    if argv and argv[0] == "--json":
        print(json.dumps(reg, indent=1))
        return 0
    print(f"TaskRail {__version__} (capability registry {reg['registry_version']})\n")
    print("Commands:")
    for cmd in reg["commands"]:
        print(f"  {cmd['cli']:<26} {cmd['summary']}")
    print("\nCapabilities:")
    for cap in reg["capabilities"]:
        print(f"  [{cap['status']}] {cap['name']}: {cap['summary']}")
    print("\nAgent skills (install by copying skills/<name>/ into your runtime's skills folder):")
    for sk in reg["skills"]:
        print(f"  {sk['name']}: {sk['summary']}")
    print("\nMore: skills/taskrail/SKILL.md, or `taskrail help --json`.")
    return 0


DISPATCH = {"stats": stats_main, "report": report_main, "optimize": optimize_main, "help": help_main}
