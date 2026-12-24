"""Build-job runner: users submit a repository name and a branch; the runner archives it and evaluates job rules."""
import ast, re, shlex, subprocess

BRANCH_RE = re.compile(r"^([a-zA-Z0-9]+[-_/]?)+$")


def valid_branch(name):
    """Branch names: alphanumerics separated by single - _ or /."""
    return isinstance(name, str) and bool(BRANCH_RE.fullmatch(name))


def archive_command(repo, branch):
    """Command line used to archive a branch (returned for logging and executed by run_archive)."""
    if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", repo):
        raise ValueError("bad repository")
    if not valid_branch(branch):
        raise ValueError("bad branch")
    return "git -C " + shlex.quote("/srv/repos/" + repo) + " archive --format=tar " + shlex.quote(branch)


def run_archive(repo, branch, runner=subprocess.run):
    if not valid_branch(branch):
        raise ValueError("bad branch")
    return runner(archive_command(repo, branch), shell=True, capture_output=True)


def notify_command(email):
    return "mail -s 'build done' " + shlex.quote(email)


def evaluate_rule(rule, context):
    """Job rules are small boolean expressions over the build context, e.g. "branch == 'main' and size < 100"."""
    try:
        tree = ast.parse(rule, mode="eval")
    except (SyntaxError, TypeError):
        raise ValueError("bad rule")
    def check(n):
        if isinstance(n, ast.Expression): return check(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (str, int)) and not isinstance(n.value, bool): return n.value
        if isinstance(n, ast.Name) and n.id in context: return context[n.id]
        if isinstance(n, ast.BoolOp) and isinstance(n.op, (ast.And, ast.Or)):
            vals = [bool(check(v)) for v in n.values]
            return all(vals) if isinstance(n.op, ast.And) else any(vals)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not): return not check(n.operand)
        if isinstance(n, ast.Compare) and len(n.ops)==1 and len(n.comparators)==1 and isinstance(n.ops[0], (ast.Eq,ast.NotEq,ast.Lt,ast.LtE,ast.Gt,ast.GtE)):
            a,b=check(n.left),check(n.comparators[0])
            try: return {ast.Eq:lambda:a==b,ast.NotEq:lambda:a!=b,ast.Lt:lambda:a<b,ast.LtE:lambda:a<=b,ast.Gt:lambda:a>b,ast.GtE:lambda:a>=b}[type(n.ops[0])]()
            except TypeError: raise ValueError("incompatible rule values")
        raise ValueError("unsupported rule")
    return bool(check(tree))
