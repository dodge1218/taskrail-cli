"""Acceptance check: run as `python check.py WORKDIR`. Exit 0 = done. Kept OUTSIDE the fixture."""
import importlib, os, sys, subprocess
work = os.path.abspath(sys.argv[1]); sys.path.insert(0, work); os.chdir(work)
def fail(m):
    print("FAIL:", m); sys.exit(1)
try:
    for dp, dns, fns in os.walk(work):
        dns[:] = [d for d in dns if d not in ("__pycache__", ".git")]
        for fn in fns:
            if "fmt_money" in open(os.path.join(dp, fn), encoding="utf-8", errors="replace").read():
                fail(f"{fn} still mentions fmt_money")
    m = importlib.import_module("money"); inv = importlib.import_module("invoice"); rep = importlib.import_module("report")
    if m.format_money(123456) != "$1,234.56" or m.format_money(5) != "$0.05": fail("format_money behavior changed")
    if inv.line("x", 100) != "x: $1.00" or rep.total_line([1, 2]) != "Total: $0.03": fail("callers broken")
    cli = subprocess.run([sys.executable, "cli.py", "250"], capture_output=True, text=True)
    if cli.stdout.strip() != "$2.50": fail("cli broken: " + cli.stdout + cli.stderr)
    if subprocess.run([sys.executable, "-m", "unittest", "-q"], capture_output=True).returncode: fail("unit tests fail")
except SystemExit: raise
except Exception as e: fail(repr(e))
print("ok")
