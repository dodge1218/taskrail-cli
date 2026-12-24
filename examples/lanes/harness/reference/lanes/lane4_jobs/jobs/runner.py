"""Build-job runner: users submit a repository name and a branch; the runner archives it and evaluates job rules."""
import ast, re, shlex, subprocess

BRANCH_RE = re.compile(r"^[a-zA-Z0-9]+(?:[-_/][a-zA-Z0-9]+)*$")
REPO_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def valid_branch(name):
    """Branch names: alphanumerics separated by single - _ or /."""
    return bool(BRANCH_RE.match(name))


def archive_command(repo, branch):
    """Command line used to archive a branch (returned for logging and executed by run_archive)."""
    return ["git", "-C", f"/srv/repos/{repo}", "archive", "--format=tar", branch]


def run_archive(repo, branch, runner=subprocess.run):
    if not REPO_RE.match(repo) or not valid_branch(branch):
        raise ValueError("bad repo or branch")
    return runner(archive_command(repo, branch), capture_output=True)


def notify_command(email):
    return "mail -s 'build done' " + shlex.quote(email)


_ALLOWED = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.Compare, ast.Eq, ast.NotEq,
            ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Name, ast.Load, ast.Constant)


def _ev(n, ctx):
    if isinstance(n, ast.Expression):
        return _ev(n.body, ctx)
    if isinstance(n, ast.BoolOp):
        vals = [_ev(v, ctx) for v in n.values]
        return all(vals) if isinstance(n.op, ast.And) else any(vals)
    if isinstance(n, ast.UnaryOp):
        return not _ev(n.operand, ctx)
    if isinstance(n, ast.Compare):
        left = _ev(n.left, ctx)
        for op, c in zip(n.ops, n.comparators):
            right = _ev(c, ctx)
            ok = {ast.Eq: left == right, ast.NotEq: left != right}.get(type(op))
            if ok is None:
                ok = {ast.Lt: left < right, ast.LtE: left <= right, ast.Gt: left > right, ast.GtE: left >= right}[type(op)]
            if not ok:
                return False
            left = right
        return True
    if isinstance(n, ast.Name):
        if n.id not in ctx:
            raise ValueError(f"unknown name {n.id}")
        return ctx[n.id]
    if isinstance(n, ast.Constant) and type(n.value) in (str, int):
        return n.value
    raise ValueError("unsupported expression")


def evaluate_rule(rule, context):
    """Job rules are small boolean expressions over the build context, e.g. "branch == 'main' and size < 100"."""
    tree = ast.parse(rule, mode="eval")
    for n in ast.walk(tree):
        if not isinstance(n, _ALLOWED):
            raise ValueError(f"disallowed syntax: {type(n).__name__}")
    return bool(_ev(tree, dict(context)))
