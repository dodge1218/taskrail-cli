"""Build-job runner: users submit a repository name and a branch; the runner archives it and evaluates job rules."""
import re, shlex, subprocess

BRANCH_RE = re.compile(r"^([a-zA-Z0-9]+[-_/]?)+$")


def valid_branch(name):
    """Branch names: alphanumerics separated by single - _ or /."""
    return bool(BRANCH_RE.match(name))


def archive_command(repo, branch):
    """Command line used to archive a branch (returned for logging and executed by run_archive)."""
    if not isinstance(repo,str) or not re.fullmatch(r"[A-Za-z0-9_-]+",repo): raise ValueError("bad repo")
    if not valid_branch(branch): raise ValueError("bad branch")
    return ["git","-C",f"/srv/repos/{repo}","archive","--format=tar",branch]


def run_archive(repo, branch, runner=subprocess.run):
    if not valid_branch(branch):
        raise ValueError("bad branch")
    return runner(archive_command(repo, branch), shell=False, capture_output=True)


def notify_command(email):
    return "mail -s 'build done' " + shlex.quote(email)


def evaluate_rule(rule, context):
    import ast
    try: tree=ast.parse(rule,mode="eval")
    except (SyntaxError,TypeError): raise ValueError("invalid rule")
    def ev(n):
        if isinstance(n,ast.Expression): return ev(n.body)
        if isinstance(n,ast.Constant) and type(n.value) in (str,int): return n.value
        if isinstance(n,ast.Name) and n.id in context: return context[n.id]
        if isinstance(n,ast.BoolOp) and isinstance(n.op,(ast.And,ast.Or)):
            vals=[bool(ev(v)) for v in n.values];return all(vals) if isinstance(n.op,ast.And) else any(vals)
        if isinstance(n,ast.UnaryOp) and isinstance(n.op,ast.Not): return not ev(n.operand)
        if isinstance(n,ast.Compare) and len(n.ops)==1:
            a,b=ev(n.left),ev(n.comparators[0]);op=n.ops[0]
            if isinstance(op,ast.Eq):return a==b
            if isinstance(op,ast.NotEq):return a!=b
            if isinstance(op,ast.Lt):return a<b
            if isinstance(op,ast.LtE):return a<=b
            if isinstance(op,ast.Gt):return a>b
            if isinstance(op,ast.GtE):return a>=b
        raise ValueError("unsupported rule")
    return bool(ev(tree))
