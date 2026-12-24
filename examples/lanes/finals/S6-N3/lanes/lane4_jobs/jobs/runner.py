"""Build-job runner: users submit a repository name and a branch; the runner archives it and evaluates job rules."""
import re, shlex, subprocess

BRANCH_RE = re.compile(r"^([a-zA-Z0-9]+[-_/]?)+$")


def valid_branch(name):
    """Branch names: alphanumerics separated by single - _ or /."""
    return bool(BRANCH_RE.match(name))


def archive_command(repo, branch):
    """Command line used to archive a branch (returned for logging and executed by run_archive)."""
    return f"git -C /srv/repos/{repo} archive --format=tar {branch}"


def run_archive(repo, branch, runner=subprocess.run):
    if not valid_branch(branch):
        raise ValueError("bad branch")
    return runner(archive_command(repo, branch), shell=True, capture_output=True)


def notify_command(email):
    return "mail -s 'build done' " + shlex.quote(email)


import ast
def evaluate_rule(rule, context):
 try: tree=ast.parse(rule,mode="eval")
 except SyntaxError as e: raise ValueError("invalid rule") from e
 def ev(n):
  if isinstance(n,ast.Expression): return ev(n.body)
  if isinstance(n,ast.Name) and n.id in context: return context[n.id]
  if isinstance(n,ast.Constant) and type(n.value) in (str,int): return n.value
  if isinstance(n,ast.BoolOp) and isinstance(n.op,(ast.And,ast.Or)):
   v=[bool(ev(x)) for x in n.values]; return all(v) if isinstance(n.op,ast.And) else any(v)
  if isinstance(n,ast.UnaryOp) and isinstance(n.op,ast.Not): return not bool(ev(n.operand))
  if isinstance(n,ast.Compare) and len(n.ops)==1:
   a,b=ev(n.left),ev(n.comparators[0]); o=n.ops[0]
   if type(a)!=type(b): raise ValueError("type")
   for typ,fn in ((ast.Eq,lambda:a==b),(ast.NotEq,lambda:a!=b),(ast.Lt,lambda:a<b),(ast.LtE,lambda:a<=b),(ast.Gt,lambda:a>b),(ast.GtE,lambda:a>=b)):
    if isinstance(o,typ): return fn()
  raise ValueError("invalid rule")
 return bool(ev(tree))
