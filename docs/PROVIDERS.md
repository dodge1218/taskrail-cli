# Provider authentication examples

TaskRail never stores keys or CLI login tokens. Run `taskrail-onboard` to create `~/.taskrail/router.json` and see each lane's state (it makes no model calls).

## API keys (pay per token)
```bash
export OPENAI_API_KEY=...        # or ANTHROPIC_API_KEY; Windows PowerShell: $env:OPENAI_API_KEY="..."
```
```jsonc
"accounts": {
  "main":   {"api_key_env": "OPENAI_API_KEY", "limit": "usd", "credit_usd": 20.0, "reserve_usd": 1.0},
  "claude": {"provider": "anthropic", "api_key_env": "ANTHROPIC_API_KEY", "limit": "usd", "credit_usd": 20.0}
}
```
A key can also come from a file you name (`"env_file": "keys/anthropic.env"`). The dollar cap is checked before each call and a reservation is written first.

A setting the router does not know is refused by name, before a key is read or anything is sent; names that start with `_` and `note`, `notes`, `comment`, `description` are comments. An OpenAI account always sends its key to `api.openai.com`. Another address (`"base_url"`) is possible only with `"provider": "anthropic"`, for a server that speaks the Anthropic Messages API. `taskrail-onboard` shows the address of each account.

Settings of an account: `kind`, `provider`, `api_key_env`, `key_var`, `env_file`, `base_url`, `anthropic_version`, `prompt_cache`, `tiers`, `spend_log`, `limit`, `credit_usd`, `reserve_usd`, `expires`, `pace_multiplier`, `free`, `shared_data`, `disabled`, `reserve`, `reserve_for`; for a CLI (`"kind": "cli"`) also `cmd`, `host`, `home`, `home_env`, `env_set`, `env_drop`, `env_keep`, `timeout_s`, `cap`, `meter`, `paid`, `allow_paid_wrapper`, `usd_per_request`, `usage_format`, `output_format`, `subscription`, `auth_probe`, `file_tools_only_note`. At the top level: `accounts`, `tiers`, `usd_per_1m`, `default_account`, `daily_token_cap`, `cache_24h_models`, `max_output_tokens_per_call`, `spend_log`, `route_log`, `policy`, `pools`, `allow_shared_data`, `allow_metered`, `economic_routing`, `resources_home`, `task_classes`. In a price: `in`, `cached`, `out`, `cache_write`, `long_prompt_mult`, `long_prompt_over`.

## Subscription CLIs you are already logged into
Log in with the vendor's own tool (`codex login`, then `codex login status`); TaskRail only launches the CLI and records its usage.
```bash
taskrail codex status             # verifies the login is a subscription login (an API-key login is refused as a subscription lane)
taskrail codex template           # prints a router lane and a resources account to paste into your config
```
```jsonc
"plus": {"kind": "cli", "cmd": ["codex", "exec", "--json", "--skip-git-repo-check", "-s", "read-only", "-"],
         "usage_format": "codex", "output_format": "codex_json", "subscription": true, "limit": "requests_per_day", "cap": 40}
```
Set a model your login supports with `-m MODEL` in `cmd` if the CLI's default is rejected. Key-like environment variables are removed from the lane's environment.

## Another machine over ssh
```jsonc
"agy_box1": {"kind": "cli", "host": "box1", "cmd": ["agy", "-p", "Read {task_file} and carry it out.", "--add-dir", "{task_dir}"]}
```
`host` is an ssh alias; each machine keeps its own CLI login. Remote lanes cannot be paid lanes.

## Policy
`"policy": {"cheap": ["free", "plus", "claude"], "mid": ["plus", "claude"]}`: tried in order; lanes that are disabled, cooling down, capped or exhausted are skipped, with the reason in `route.jsonl`.
Opt-in economic ordering (prepaid before metered, perishable capacity first, metered refused unless allowed): see [RESOURCES.md](RESOURCES.md).
