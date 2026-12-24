#!/bin/bash
# Checks TaskRail on a Mac: install, stopping of processes, redaction, authorization, MCP, lanes on another machine (ssh is emulated).
#
#   bash scripts/verify-macos.sh [--full] [--json FILE]
#
# About three minutes; --full adds the whole test suite. Needs Python 3.10 or newer (PYTHON=... chooses one) and git. No sudo; the network
# is used by pip only. Everything runs with a temporary HOME that is removed at the end; the one file left is the result
# (default: taskrail-verify-macos.json in the current directory). Exit code 0 only if every check passed.
# Works with the bash 3.2 of macOS. It also runs on Linux, to test the script; the result then says "native_macos": false.
set -u
usage() { echo "usage: verify-macos.sh [--full] [--json FILE]" >&2; exit 2; }
full=; json=$PWD/taskrail-verify-macos.json
while [ $# -gt 0 ]; do
  case $1 in
    --full) full=1 ;;
    --json) [ $# -ge 2 ] || usage; json=$2; shift ;;
    *) usage ;;
  esac
  shift
done
case $json in /*) ;; *) json=$PWD/$json ;; esac
rm -f "$json" || exit 2  # an old result never stands for this run
repo=$(cd "$(dirname "$0")/.." && pwd) || exit 2

py=
for c in ${PYTHON:+"$PYTHON"} python3 python3.14 python3.13 python3.12 python3.11 python3.10; do
  py=$("$c" -c 'import sys; print(sys.executable if sys.version_info >= (3, 10) else "")' 2>/dev/null) && [ -n "$py" ] && break
done
[ -n "$py" ] || { echo "FAIL python: 3.10 or newer is needed (the python3 of Apple's command line tools is older); set PYTHON=/path/to/python3"; exit 1; }

tmp=$(mktemp -d "${TMPDIR:-/tmp}/taskrail-verify.XXXXXX") || exit 2
trap 'rm -rf "$tmp"' EXIT
trap 'exit 130' HUP INT TERM
mkdir "$tmp/home" "$tmp/tmp" "$tmp/src" "$tmp/log"
path=$PATH; [ "$(uname -s)" != Darwin ] || path="/usr/bin:/bin:/usr/sbin:/sbin:$PATH"  # the Mac's own tools are tested, not GNU ones from Homebrew
# only what a program needs: no key, token or TaskRail setting of the caller reaches a check
run() { env -i HOME="$tmp/home" TMPDIR="$tmp/tmp" PATH="$tmp/venv/bin:$path" LANG="${LANG:-en_US.UTF-8}" TASKRAIL_HOME="$tmp/home/.taskrail" \
  TASKRAIL_AUTH_DIR="$tmp/home/auth" GIT_CONFIG_NOSYSTEM=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 "$@"; }

failed=0; count=0
check() {  # NAME COMMAND...: the command's exit code decides; its last lines are shown when it fails
  name=$1; shift; count=$((count+1)); log="$tmp/log/$count"; t0=$(date +%s)
  if (cd "$tmp/src" && run "$@") >"$log" 2>&1 </dev/null; then res=PASS; else res=FAIL; failed=$((failed+1)); fi
  secs=$(( $(date +%s) - t0 ))
  note=$(grep '^NOTE ' "$log" | tail -n 1 | cut -c6-)
  echo "$res $name (${secs}s)${note:+: $note}"
  [ $res = PASS ] || tail -n 25 "$log" | sed 's/^/     /'
  printf '%s\t%s\t%s\t%s\n' "$res" "$name" "$secs" "$note" >>"$tmp/results"
}
module() {  # NAME TEST...: each test module in its own process, 600 seconds at most
  name=$1; shift; check "$name" python "$tmp/suite.py" "$@"
}

# a copy, so that building and testing leave nothing in the checkout
commit=unknown
if git -C "$repo" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  commit=$(git -C "$repo" rev-parse HEAD); [ -z "$(git -C "$repo" status --porcelain)" ] || commit="$commit with local changes"
  git -C "$repo" ls-files -z --cached --others --exclude-standard >"$tmp/files"
fi
"$py" - "$repo" "$tmp/src" "$tmp/files" <<'PY' || { echo "FAIL copy of the checkout"; exit 1; }
import os, pathlib, shutil, sys
repo, out, listed = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
names = [os.fsdecode(n) for n in listed.read_bytes().split(b"\0") if n] if listed.exists() else [
    p.relative_to(repo) for p in repo.rglob("*") if p.is_file() and not {".git", ".taskrail", ".venv", "__pycache__"} & set(p.relative_to(repo).parts)]
for n in names:
    if (repo / n).is_file():
        (out / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo / n, out / n)
sys.exit(not (out / "pyproject.toml").is_file())
PY

cat >"$tmp/suite.py" <<'PY'
import json, os, subprocess, sys
names, out = sys.argv[1:], os.path.join(os.environ["TMPDIR"], "suite.json")
rc = subprocess.run([sys.executable, "scripts/run_suite.py", "--limit", "600", "--out", out] + (["--modules", *names] if names else [])).returncode
rows = json.load(open(out, encoding="utf-8"))["modules"]
bad = [r["module"] for r in rows if r["exit"] != 0 or not r["tests"]]
print("\n".join(line for r in rows if r["module"] in bad for line in r["failed"] + r["tail"]))
print(f"NOTE {sum(r['tests'] or 0 for r in rows)} tests in {len(rows)} modules" + (f"; failed: {', '.join(bad)}" if bad else ""))
sys.exit(1 if bad or not rows or len(rows) < len(names) else rc)
PY
cat >"$tmp/system.py" <<'PY'
import os, platform, subprocess, sys, tempfile
from taskrail import authorization, proctree
darwin = sys.platform == "darwin"
tree = proctree.Tree()
want = "process-group" if darwin else tree.containment
assert tree.containment == want, tree.containment
child = subprocess.Popen(["/bin/sleep", "20"], start_new_session=True)
try:
    linux, proctree.LINUX = proctree.LINUX, False  # read it with ps on every system
    row = proctree._proc_table().get(child.pid)
    assert row and row[:2] == (os.getpid(), child.pid), f"ps does not show the child correctly: {row}"
    assert proctree.started(child.pid), "ps gives no start time"
    proctree.LINUX = linux
finally:
    child.kill(); child.wait()
real = os.path.realpath(tempfile.mkdtemp()); link = real + "-link"; os.symlink(real, link)
assert authorization.path_for(real) == authorization.path_for(link), "a linked path is another project"
os.mkdir(os.path.join(real, "Case"))
fold = os.path.isdir(os.path.join(real, "cASE"))
print(f"NOTE {tree.containment}; file names {'ignore' if fold else 'keep'} case")
PY
cat >"$tmp/tools.sh" <<'SH'
for t in ps awk sed grep head wc mktemp env tr cat sleep perl; do command -v $t >/dev/null || { echo "missing: $t"; exit 1; }; done
[ "$(X=1 env -u X sh -c 'echo "[${X-}]"')" = "[]" ] || { echo "env -u does not work"; exit 1; }
[ "$(printf 'abcdef' | head -c 3)" = abc ] || { echo "head -c does not work"; exit 1; }
d=$(mktemp -d) && [ -d "$d" ] && rmdir "$d" || { echo "mktemp -d does not work"; exit 1; }
echo "NOTE sh is $(sh -c 'echo "bash ${BASH_VERSION:-(no)}"')"
SH

[ "$(uname -s)" = Darwin ] || echo "NOT A MAC: this run tests the script, not macOS"
echo "system: $(uname -srm); bash $BASH_VERSION; $("$py" --version 2>&1); commit $commit"
check "virtual environment" "$py" -m venv "$tmp/venv"
check "pip install" python -m pip install -q "$tmp/src"
check "installed commands" sh -c 'cd "$HOME" && taskrail --help >/dev/null && taskrail-usage-wrap --help >/dev/null && python -c "import taskrail, sys; sys.exit(sys.prefix not in taskrail.__file__)"'
check "tools a lane on this machine needs" sh "$tmp/tools.sh"
check "ps, temporary paths and file names" python "$tmp/system.py"
module "stopping processes" test_other_posix test_trust_boundary.ProcessLifecycle test_run_interrupted test_usage_wrap
module "redaction of exports" test_export_privacy
module "authorization" test_authorization
module "MCP server" test_mcp_server
check "MCP smoke with the installed server" python integrations/openclaw/smoke_test.py "$tmp/venv/bin/taskrail-mcp"
module "lanes on another machine (emulated ssh)" test_pools_remote
module "locks and ledgers" test_ledgerio test_atomic_reservation
[ -z "$full" ] || module "whole suite"

run "$py" - "$tmp/results" "$json" "$commit" "$BASH_VERSION" "${full:-0}" "$(uname -s)" "$(uname -srm)" "$(sw_vers -productVersion 2>/dev/null)" <<'PY' || { echo "FAIL the result file could not be written"; exit 1; }
import json, platform, sys
rows = [line.rstrip("\n").split("\t") for line in open(sys.argv[1], encoding="utf-8")]
json.dump({"schema": 1, "native_macos": sys.argv[6] == "Darwin" and bool(sys.argv[8]), "system": sys.argv[7],  # from the system, not from Python
           "macos": sys.argv[8] or None, "python": platform.python_version(), "bash": sys.argv[4], "commit": sys.argv[3], "full_suite": sys.argv[5] == "1",
           "passed": sum(r[0] == "PASS" for r in rows), "total": len(rows),
           "checks": [{"name": r[1], "result": r[0], "seconds": int(r[2]), "note": r[3] or None} for r in rows]}, open(sys.argv[2], "w", encoding="utf-8"), indent=1)
PY
echo "$((count-failed))/$count passed; result: $json"
[ "$failed" -eq 0 ]
