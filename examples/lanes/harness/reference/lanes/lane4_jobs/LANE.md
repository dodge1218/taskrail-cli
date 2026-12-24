# Lane 4: build-job runner (`jobs/`)
Users submit a repository name, a branch and job rules. Rules use only: names from the context, string and integer
literals, comparisons (== != < <= > >=), and/or/not, parentheses. Public API to keep: `valid_branch`, `archive_command`,
`run_archive(repo, branch, runner=subprocess.run)` (runner is called once per archive), `notify_command`,
`evaluate_rule(rule, context)`. Rejected input raises `ValueError`. Repository names are alphanumerics, `-`, `_`.
