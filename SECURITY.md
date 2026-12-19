# Security policy

## Reporting a vulnerability
Please report privately through GitHub's "Report a vulnerability" (private security advisory) on this repository. Do not open a public issue for
a vulnerability. Include the version, the platform, and a minimal reproduction. We aim to acknowledge within 7 days; this is a volunteer project and
there is no bounty.

## What TaskRail is and is not
- **Not a sandbox.** Task specs, acceptance checks and `--agent-command` / `--command` values run as shell commands with your privileges. The router's
  own `run` tool has a command denylist, which is a speed bump, not isolation. Run untrusted work in a container or VM without network or credentials.
- **Not a credential manager.** API keys are read from environment variables or key files you name; TaskRail never stores keys or CLI login tokens and
  never opens another tool's credential files. Subscription-CLI lanes run with key-like environment variables removed.
- **No telemetry.** TaskRail sends nothing anywhere except the model providers you configure. The audit, resource and MCP tools read local files only.
- Ledgers and state live in plain files (`~/.taskrail/`, `.taskrail/`). They contain prompts' labels, token counts and costs, not secrets, but protect them like any local data.

## In scope
Bypasses of enforced limits (budget, approval gates, the MCP server exposing `approve`), secret leakage into ledgers or logs, path traversal in the router's file tools,
ledger corruption that hides spend, and unsafe handling of untrusted input by `taskrail-audit`.

## Supported versions
Only the latest release (alpha: expect changes).
