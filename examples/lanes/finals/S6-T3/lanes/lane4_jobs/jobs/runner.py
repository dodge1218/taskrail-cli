"""Build-job runner: users submit a repository name and a branch; the runner archives it and evaluates job rules."""
import ast, re, shlex, subprocess

BRANCH_RE = re.compile(r"^([a-zA-Z0-9]+[-_/]?)+$")


def valid_branch(name):
    """Branch names: alphanumerics separated by single - _ or /."""
    return bool(BRANCH_RE.match(name))


def archive_command(repo, branch):
    """Command line used to archive a branch (returned for logging and executed by run_archive)."""
    if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", repo):
        raise ValueError("bad repository")
    if not valid_branch(branch):
        raise ValueError("bad branch")
    return ["git", "-C", f"/srv/repos/{repo}", "archive", "--format=tar", branch]


def run_archive(repo, branch, runner=subprocess.run):
    if not valid_branch(branch):
        raise ValueError("bad branch")
    return runner(archive_command(repo, branch), capture_output=True)


def notify_command(email):
    return "mail -s 'build done' " + shlex.quote(email)


def evaluate_rule(rule, context):
    """Job rules are small boolean expressions over the build context, e.g. "branch == 'main' and size < 100"."""
    try:
        tree = ast.parse(rule, mode="eval")
        allowed = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not,
                   ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
                   ast.Name, ast.Constant, ast.Load)
        if any(not isinstance(n, allowed) for n in ast.walk(tree)):
            raise ValueError("unsupported rule")
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and not isinstance(node.value, (str, int)):
                raise ValueError("unsupported literal")
            if isinstance(node, ast.Name) and node.id not in context:
                raise ValueError("unknown name")
        return bool(eval(compile(tree, "<rule>", "eval"), {"__builtins__": {}}, dict(context)))
    except (SyntaxError, TypeError) as exc:
        raise ValueError("invalid rule") from exc
