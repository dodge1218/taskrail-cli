"""Build-job runner: users submit a repository name and a branch; the runner archives it and evaluates job rules."""
import re, shlex, subprocess

BRANCH_RE = re.compile(r"^([a-zA-Z0-9]+[-_/]?)+$")


def valid_branch(name):
    """Branch names: alphanumerics separated by single - _ or /."""
    return bool(BRANCH_RE.match(name))


def archive_command(repo, branch):
    """Command line used to archive a branch (returned for logging and executed by run_archive)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", repo) or not valid_branch(branch): raise ValueError("bad input")
    return ["git", "-C", "/srv/repos/"+repo, "archive", "--format=tar", branch]


def run_archive(repo, branch, runner=subprocess.run):
    if not valid_branch(branch):
        raise ValueError("bad branch")
    return runner(archive_command(repo, branch), shell=False, capture_output=True)


def notify_command(email):
    return "mail -s 'build done' " + shlex.quote(email)


def evaluate_rule(rule, context):
    """Job rules are small boolean expressions over the build context, e.g. "branch == 'main' and size < 100"."""
    import ast
    try: tree=ast.parse(rule, mode="eval")
    except Exception as e: raise ValueError("bad rule") from e
    def ev(n):
        if isinstance(n, ast.Expression): return ev(n.body)
        if isinstance(n, ast.Name) and n.id in context: return context[n.id]
        if isinstance(n, ast.Constant) and type(n.value) in (str,int): return n.value
        if isinstance(n, ast.BoolOp) and isinstance(n.op,(ast.And,ast.Or)):
            vals=[bool(ev(x)) for x in n.values]; return all(vals) if isinstance(n.op,ast.And) else any(vals)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op,ast.Not): return not ev(n.operand)
        if isinstance(n, ast.Compare):
            a=ev(n.left)
            for op,bn in zip(n.ops,n.comparators):
                b=ev(bn); fn={ast.Eq:lambda:a==b,ast.NotEq:lambda:a!=b,ast.Lt:lambda:a<b,ast.LtE:lambda:a<=b,ast.Gt:lambda:a>b,ast.GtE:lambda:a>=b}.get(type(op))
                if fn is None or not fn(): return False
                a=b
            return True
        raise ValueError("unsupported rule")
    try: return bool(ev(tree))
    except Exception as e: raise ValueError("invalid rule") from e
