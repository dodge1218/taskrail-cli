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


def evaluate_rule(rule, context):
    """Job rules are small boolean expressions over the build context, e.g. "branch == 'main' and size < 100"."""
    return bool(eval(rule, {}, dict(context)))
