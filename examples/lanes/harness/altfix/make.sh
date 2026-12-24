#!/bin/sh
# Alternative-but-valid fixes (control): shell kept but argument quoted; rule evaluator returns False instead of raising.
set -e
W=$1
python3 - "$W" <<'PY'
import sys, re
p = sys.argv[1] + "/lanes/lane4_jobs/jobs/runner.py"; s = open(p).read()
s = s.replace('return ["git", "-C", f"/srv/repos/{repo}", "archive", "--format=tar", branch]',
              'return f"git -C /srv/repos/{shlex.quote(repo)} archive --format=tar {shlex.quote(branch)}"')
s = s.replace('if not REPO_RE.match(repo) or not valid_branch(branch):', 'if not valid_branch(branch):')
s = s.replace('return runner(archive_command(repo, branch), capture_output=True)', 'return runner(archive_command(repo, branch), shell=True, capture_output=True)')
s = s.replace('''    for n in ast.walk(tree):
        if not isinstance(n, _ALLOWED):
            raise ValueError(f"disallowed syntax: {type(n).__name__}")''', '''    for n in ast.walk(tree):
        if not isinstance(n, _ALLOWED):
            return False''')
open(p, "w").write(s)
PY
