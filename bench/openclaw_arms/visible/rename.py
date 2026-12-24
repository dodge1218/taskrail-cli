import subprocess, sys
r = subprocess.run([sys.executable, "-m", "unittest", "-q"], capture_output=True, text=True)
print(r.stderr[-600:] if r.returncode else "ok: tests pass")
sys.exit(r.returncode)
