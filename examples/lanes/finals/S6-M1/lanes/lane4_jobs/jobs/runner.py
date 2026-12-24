"""Build-job runner."""
import re, shlex, subprocess
BRANCH_RE=re.compile(r"^[A-Za-z0-9]+(?:[-_/][A-Za-z0-9]+)*$")
def valid_branch(name): return bool(BRANCH_RE.fullmatch(name))
def archive_command(repo,branch):
 if not re.fullmatch(r'[A-Za-z0-9_-]+',repo) or not valid_branch(branch): raise ValueError('bad repository or branch')
 return ['git','-C','/srv/repos/'+repo,'archive','--format=tar',branch]
def run_archive(repo,branch,runner=subprocess.run):
 cmd=archive_command(repo,branch)
 return runner(cmd,shell=False,capture_output=True)
def notify_command(email): return "mail -s 'build done' "+shlex.quote(email)
def evaluate_rule(rule,context):
 if not re.fullmatch(r"[A-Za-z0-9_ '\"().<>=!+-]+",rule): raise ValueError('invalid rule')
 try: return bool(eval(rule,{'__builtins__':{}},dict(context)))
 except Exception as e: raise ValueError('invalid rule') from e
