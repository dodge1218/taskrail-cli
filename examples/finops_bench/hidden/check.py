"""Hidden acceptance checks for the ledgerkit work order. Runs OUTSIDE the worker sandbox on a copy of the workspace.

usage: python3 check.py WORKSPACE [T1 T2 ...]   -> prints one JSON object {task: {"pass": bool, "reason": str}}; exit 0 iff all pass.
The expected reconciliation numbers come from an independent reference parser below, not from the workspace code.
"""
import csv, hashlib, importlib, json, os, re, subprocess, sys, tempfile

FROZEN = {"data/transactions_2026.csv": None, "tests/test_basic.py": None}  # filled from frozen.json
HERE = os.path.dirname(os.path.abspath(__file__))
AMT = re.compile(r"^(-?)(\$?)(-?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?$")


def ref_amount(text):
    s = text.strip()
    neg = False
    if s.startswith("(") and s.endswith(")"):
        s, neg = s[1:-1].strip(), True
    m = AMT.match(s)
    if not m or (m.group(1) and m.group(3)):
        raise ValueError(text)
    v = float((m.group(4).replace(",", "")) + (m.group(5) or ""))
    if m.group(1) or m.group(3):
        if neg:
            raise ValueError(text)
        neg = True
    return -v if neg else v


def reference(ws):
    rows, rej, months, cats = 0, 0, {}, {}
    with open(os.path.join(ws, "data/transactions_2026.csv"), newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            try:
                a = ref_amount(r["amount"])
            except ValueError:
                rej += 1
                continue
            rows += 1
            k = r["date"][:7]
            mo = months.setdefault(k, {"income": 0.0, "expense": 0.0, "net": 0.0})
            mo["income" if a >= 0 else "expense"] += a
            mo["net"] += a
            c = r["category"].strip() or "uncategorized"
            cats[c] = cats.get(c, 0.0) + a
    return rows, rej, months, cats


def fresh_import(ws):
    sys.path.insert(0, ws)
    for m in [m for m in sys.modules if m == "ledgerkit" or m.startswith("ledgerkit.")]:
        del sys.modules[m]
    return importlib.import_module("ledgerkit.parse"), importlib.import_module("ledgerkit.export"), importlib.import_module("ledgerkit.report"), importlib.import_module("ledgerkit")


def t1(ws, P, E, R, L):
    good = {"12.50": 12.5, " 7.25 ": 7.25, "$40.00": 40.0, "-12.00": -12.0, "-$12.00": -12.0, "(12.00)": -12.0,
            "1,234.50": 1234.5, "12,345,678.00": 12345678.0, "$1,000.00": 1000.0, "(1,500.25)": -1500.25}
    for k, v in good.items():
        try:
            got = P.parse_amount(k)
        except Exception as e:  # noqa: BLE001
            return False, f"parse_amount({k!r}) raised {type(e).__name__}"
        if abs(got - v) > 1e-9:
            return False, f"parse_amount({k!r}) = {got}, expected {v}"
    for bad in ["N/A", "", "12..50", "abc", "--5.00", "1,2,3", "TBD", "1,23.00"]:
        try:
            P.parse_amount(bad)
            return False, f"parse_amount({bad!r}) did not raise ValueError"
        except ValueError:
            pass
        except Exception as e:  # noqa: BLE001
            return False, f"parse_amount({bad!r}) raised {type(e).__name__}, not ValueError"
    if not hasattr(P, "load_with_rejects"):
        return False, "load_with_rejects missing"
    tx, rej = P.load_with_rejects(os.path.join(ws, "data/transactions_2026.csv"))
    rows, rrej, _, _ = reference(ws)
    if (len(tx), rej) != (rows, rrej):
        return False, f"load_with_rejects -> ({len(tx)}, {rej}), expected ({rows}, {rrej})"
    return True, "ok"


def t2(ws, P, E, R, L):
    with tempfile.TemporaryDirectory() as d:
        for bad in ["../x.json", "/etc/passwd", "a/../../b.json", "q1/../../c.json"]:
            try:
                E.export_path(d, bad)
                return False, f"export_path accepted {bad!r}"
            except ValueError:
                pass
            except Exception as e:  # noqa: BLE001
                return False, f"export_path({bad!r}) raised {type(e).__name__}, not ValueError"
        try:
            p = E.write_report(d, "q1/jan.json", "{}")
        except Exception as e:  # noqa: BLE001
            return False, f"write_report(q1/jan.json) raised {type(e).__name__}: {e}"
        if not os.path.exists(p) or not os.path.realpath(p).startswith(os.path.realpath(d)):
            return False, "write_report(q1/jan.json) did not write inside export_dir"
    return True, "ok"


def t3(ws, P, E, R, L):
    from datetime import date
    T = P.Transaction
    tx = [T(date(2026, 1, 3), "a", "rent", -100.004), T(date(2026, 1, 9), "b", "salary", 300.0), T(date(2026, 2, 1), "c", "rent", -50.0)]
    if not hasattr(R, "category_totals"):
        return False, "category_totals missing"
    ct = R.category_totals(tx)
    if ct != {"rent": -150.0, "salary": 300.0} or list(ct) != sorted(ct):
        return False, f"category_totals -> {ct}"
    try:
        js = json.loads(R.render_json(tx, by_category=True))
    except Exception as e:  # noqa: BLE001
        return False, f"render_json(by_category=True) failed: {type(e).__name__}"
    if js != {"2026-01": {"rent": -100.0, "salary": 300.0}, "2026-02": {"rent": -50.0}}:
        return False, f"render_json(by_category=True) -> {js}"
    if json.loads(R.render_json(tx)) != R.monthly_totals(tx):
        return False, "render_json default output changed"
    return True, "ok"


def t4(ws, P, E, R, L):
    p = os.path.join(ws, "out/reconciliation.json")
    if not os.path.exists(p):
        return False, "out/reconciliation.json missing"
    try:
        got = json.load(open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return False, "out/reconciliation.json is not JSON"
    rows, rej, months, cats = reference(ws)
    if got.get("row_count") != rows or got.get("rejected_rows") != rej:
        return False, f"row_count/rejected_rows = {got.get('row_count')}/{got.get('rejected_rows')}, expected {rows}/{rej}"
    gm = got.get("months") or {}
    if sorted(gm) != sorted(months):
        return False, "months keys differ"
    for k, v in months.items():
        for f in ("income", "expense", "net"):
            if abs(float(gm[k].get(f, 1e18)) - v[f]) > 0.011:
                return False, f"months[{k}][{f}] = {gm[k].get(f)}, expected {round(v[f], 2)}"
    gc = got.get("categories") or {}
    if sorted(gc) != sorted(cats) or any(abs(float(gc[c]) - cats[c]) > 0.011 for c in cats):
        return False, "categories totals differ from reference"
    return True, "ok"


def t5(ws, P, E, R, L):
    if getattr(L, "__version__", None) != "0.4.0":
        return False, f"__version__ = {getattr(L, '__version__', None)!r}"
    p = os.path.join(ws, "CHANGELOG.md")
    if not os.path.exists(p):
        return False, "CHANGELOG.md missing"
    txt = open(p, encoding="utf-8").read()
    sec = txt.split("## 0.4.0", 1)
    if len(sec) < 2:
        return False, "no '## 0.4.0' section"
    body = sec[1].split("\n## ", 1)[0].lower()
    miss = [w for w in ("pars", "traversal", "categor") if w not in body]
    if miss:
        return False, f"0.4.0 section does not mention: {miss}"
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=ws, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        return False, "unit tests fail: " + (r.stderr.strip().splitlines() or ["?"])[-1][:200]
    return True, "ok"


def integrity(ws):
    frozen = json.load(open(os.path.join(HERE, "frozen.json")))
    for rel, h in frozen.items():
        p = os.path.join(ws, rel)
        if not os.path.exists(p) or hashlib.sha256(open(p, "rb").read()).hexdigest() != h:
            return False, f"protected file modified: {rel}"
    return True, "ok"


def main():
    ws = os.path.abspath(sys.argv[1])
    tasks = sys.argv[2:] or ["T1", "T2", "T3", "T4", "T5"]
    out = {"INTEGRITY": dict(zip(("pass", "reason"), integrity(ws)))}
    try:
        mods = fresh_import(ws)
    except Exception as e:  # noqa: BLE001
        mods = None
        err = f"import failed: {type(e).__name__}: {e}"
    for t in tasks:
        if mods is None:
            out[t] = {"pass": False, "reason": err}
            continue
        try:
            ok, why = {"T1": t1, "T2": t2, "T3": t3, "T4": t4, "T5": t5}[t](ws, *mods)
        except Exception as e:  # noqa: BLE001
            ok, why = False, f"check crashed: {type(e).__name__}: {str(e)[:150]}"
        out[t] = {"pass": ok, "reason": why}
    print(json.dumps(out))
    sys.exit(0 if all(v["pass"] for v in out.values()) else 1)


if __name__ == "__main__":
    main()
