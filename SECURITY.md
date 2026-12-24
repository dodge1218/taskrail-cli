# Security policy

## Reporting a vulnerability
Report privately. Do not open a public issue, pull request or discussion for a vulnerability.

1. **Preferred: GitHub private vulnerability reporting.** Open the repository's **Security** tab and choose **Report a vulnerability**
   (direct link: https://github.com/dodge1218/taskrail-cli/security/advisories/new; you need to be signed in to GitHub). The report is
   visible only to you and the maintainer.
2. **Fallback:** if you cannot use that form, open an issue that says only that you want to report something privately. No details.

Please include the affected version or commit, your platform, the impact, and a minimal reproduction. There is no bounty; this is a
small volunteer-maintained project.

## What happens after you report
- **Acknowledgement** within 7 days, and a first assessment (confirmed, needs more information, or not a vulnerability) within 14 days.
- **Confidential triage and fix.** Discussion happens in the private advisory (or by email). A fix may be developed in the advisory's
  temporary private fork. Nothing about an unresolved report is published: no public issue, commit message or changelog entry names it
  before the advisory is published.
- **Coordinated disclosure.** We agree a disclosure date with you, normally when a fixed release is available and at most 90 days after
  the report unless we agree otherwise. The fix and a GitHub Security Advisory (GHSA) are published together where possible; if a fix has to go out first,
  the advisory follows on the date agreed with you.
- **CVE.** For a confirmed vulnerability in a released version, we request a CVE through GitHub's advisory process (GitHub is a CVE
  Numbering Authority) unless you would prefer otherwise.
- **Credit.** Reporters are credited in the advisory by the name or handle they choose, or anonymously if they prefer.

## What TaskRail is and is not
- **Not a sandbox.** Task specs, acceptance checks and `--agent-command` / `--command` values run as shell commands with your privileges. The router's
  own `run` tool has a command denylist, which is a speed bump, not isolation. Run untrusted work in a container or VM without network or credentials.
- **What a launched process inherits.** Workers, acceptance checks, tool commands and notification hooks never receive TaskRail's signing key or seal
  directory. Commands chosen by a model also start without secret-named variables, also those your shell profile sets, except names in
  `TASKRAIL_ENV_KEEP`; the provider key is removed in any case. Workers and checks do receive your other environment
  variables unless you set `TASKRAIL_SCRUB_ENV=1`. A process running as your OS user can still read your files; see docs/TRUST_BOUNDARY.md.
- **Token budgets are cooperative.** `--max-tokens` counts what the worker reports. Impossible reports are rejected and a worker that reports nothing
  is recorded as uncounted, but a worker that under-reports is not detected. Money caps on router lanes are reserved before each call by TaskRail itself.
- **Not a credential manager.** API keys are read from environment variables or key files you name; TaskRail never stores keys or CLI login tokens and
  never opens another tool's credential files. Subscription-CLI lanes run with key-like environment variables removed.
- **No telemetry.** TaskRail sends nothing anywhere except the model providers you configure. The audit, resource and MCP tools read local files only.
- Ledgers and state live in plain files (`~/.taskrail/`, `.taskrail/`). They contain prompts' labels, token counts and costs, not secrets, but protect them like any local data.

## In scope
Bypasses of enforced limits (budget, approval gates, the MCP server exposing `approve`), secret leakage into ledgers or logs, path traversal in the router's file tools,
ledger corruption that hides spend, and unsafe handling of untrusted input by `taskrail-audit`.

## Supported versions
Only the latest release (alpha: expect changes).
