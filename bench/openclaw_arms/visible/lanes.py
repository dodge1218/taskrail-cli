import pathlib, subprocess, sys
ok = True
for lane in @LANES@:
    r = subprocess.run([sys.executable, str(pathlib.Path(__file__).with_name("accept.py")), "lanes/" + lane], capture_output=True, text=True)
    print((r.stdout + r.stderr[-300:]).strip())
    ok = ok and r.returncode == 0
sys.exit(0 if ok else 1)
