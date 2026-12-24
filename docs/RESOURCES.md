# Resource accounting

TaskRail keeps one ledger for every kind of intelligence it can use, because they have different economics:

| mechanism | what one more token costs | what is scarce |
|---|---|---|
| `subscription` (Claude Code, Codex, Gemini CLI, ...) | nothing at the margin | the weekly allowance; unused capacity is perishable |
| `metered` (API key) | cash, every token | the cash budget |
| `promo` (credits) | nothing, until they expire | time |
| `free` (free-tier key) | nothing | daily caps; may share data |
| `local` | compute | hardware |

API-equivalent price is carried as a **reference value**. It answers "what would this have cost at list price", never "what did it cost". Abundant prepaid
capacity should be used productively, not conserved against a hypothetical invoice; scarce capacity has an opportunity cost that rises as it runs out.

## Honesty rules (all tested in `tests/test_resources.py`)
* Every figure carries a quality label: `observed` (read from a provider or receipt), `calculated` (derived by us from observed numbers), `reported` (a person said so),
  `estimated`, or `unavailable`. A total is as good as its worst input and says so; a sum with missing parts is a lower bound (`estimated`), never exact.
* A subscription's allowance percentage appears only from provider telemetry or an explicit maintainer statement (shown as `reported`, as a bound). Never inferred from tokens.
* Idempotent ingestion: every record has a deterministic id; re-ingesting a transcript, receipt or ledger adds nothing. Resumed and compacted sessions that replay
  message ids count once. Concurrent writers append under one cross-process lock hold (check-then-append), so overlapping ingests cannot double count.
* Duplicate sources are reconciled by an explicit rule, never silently: a native session log beats a receipt or router row that names the same session (the native record
  inherits the TaskRail attribution; the shadowed record is listed). A look-alike with no session id is only **flagged** and still counted.
* Malformed lines and invalid records are preserved in side files (`resources.jsonl.quarantine.jsonl`, `resources.jsonl.invalid.jsonl`), excluded from totals, and counted in
  the report, which then says `Data quality: partial` with the reasons. Missing telemetry is reported as missing.
* Plan epochs: the same plan name can span different subscription periods, so a plan entry may carry `active_from`; earlier usage goes to `<account>_prior`
  and is never credited to the current subscription.
* Provider windows are per account (observed reset time, else a configured rule labelled `estimated`, else none). No two providers are assumed to reset together.
* Credentials are never opened. Only usage fields are read from native logs, and a test asserts `auth.json` is not touched.

## Commands
```
taskrail resources ingest [--claude] [--codex] [--ledger P ...] [--receipts D ...] [--since ISO] [--rebuild]
taskrail resources report [--format footer|detailed|json] [--window provider|calendar|rolling7|billing|day] [--session ID] [--run LABEL] [--since ISO] [--check-auth]
taskrail resources explain          # every total back to its records, plus everything excluded and why
taskrail resources observe --account A --used-pct 18.4 --resets-at ISO [--reported]
taskrail resources credit --account A --grant-usd 100 --expires ISO | --balance-usd 90
taskrail resources priority [--tier mid] [--allow-metered]
taskrail codex status | template | validate [--record]
taskrail-router ... --resource-footer   # prints the footer to stderr when a run ends (or set TASKRAIL_RESOURCE_FOOTER=1)
```
`--rebuild` re-derives automatic records into a side file, copies the store to `resources.jsonl.bak-<ts>` and then replaces it in one step, so an interrupted
rebuild leaves the old store in place (a leftover `resources.jsonl.rebuild-*` can be deleted). Manual observations, credits and validations are kept.
Records that their source no longer yields are kept too, marked `source_missing`, counted in the command's output and named in the report's data quality. They keep the values and attribution of their first
import: a rebuild cannot correct them. A ledger that was moved is recognised by the ids of its rows; rows without an id are kept and marked, so check for
double counting after moving such a ledger. Two limits: a receipt edited after its import counts as a second receipt, and a receipt (or routed call) whose
session has a native transcript is left out in favour of the transcript, even when that transcript is incomplete.
Compressed Codex sessions (`.jsonl.zst`) cannot be read; the ingest output says how many there are. To go back, copy the `.bak-<ts>` file over
`resources.jsonl`. `--rebuild` cannot be combined with `--since`. Source entries in `resources.json` may be globs.

`resources` output is a private display: account, model, session and path names appear as recorded. To share figures use `taskrail stats --export` or `taskrail-audit`, which redact.

## Configuration (`~/.taskrail/resources.json`)
```json
{"accounts": {
   "claude_code": {"provider": "anthropic", "mechanism": "subscription", "fee_usd_month": 100,
                   "reported_allowance": {"used_pct_max": 20, "note": "maintainer statement"}},
   "codex_pro":   {"provider": "openai", "mechanism": "subscription", "fee_usd_month": 200, "plan": "pro",
                   "telemetry": "codex_sessions", "tiers": ["mid", "heavy"], "require_validation": true},
   "paid":        {"mechanism": "metered"}, "free": {"mechanism": "free"},
   "promo_x":     {"mechanism": "promo", "expiring_days": 14}},
 "codex": {"plan_accounts": {"pro": {"account": "codex_pro", "active_from": "ISO", "prior_account": "codex_pro_prior"}, "plus": "codex_plus"}},
 "priority": ["free", "subscription:codex_pro", "subscription", "promo", "metered"],
 "sources": {"claude": "~/.claude/projects", "codex": "~/.codex/sessions", "ledgers": ["path/or/glob.jsonl"]}}
```
Nothing is displayed for accounts that are not configured or have no data (compact view hides idle lanes; `detailed` shows all).

## What the providers actually expose (verified on this machine, 2026-12-19)
* **Codex**: the CLI writes `rate_limits` into each session log: used percent, window length (300 min and 10080 min), and reset epoch, plus the plan name. That is authoritative
  telemetry, so weekly allowance used/left and the reset time are `observed`.
* **Claude Code**: local transcripts carry token usage per message but **no allowance percentage or reset time**. The allowance stays `unavailable` (or an maintainer-`reported` bound)
  until the provider exposes it or the maintainer records an observation with `observe`. Tokens in the window are measured, not converted into a percentage.

## Economic routing (`Economics`, opt-in)
Default priority: free > Codex-Pro-class prepaid > other prepaid subscription > expiring promo credits > metered, when model capability is adequate. Dynamic rules, each
explained in the returned reasons: perishable surplus (remaining share above remaining-time share) raises a lane; scarcity (< `scarce_pct` left) drops it below promo
credits; credits expiring within `expiring_days` rise; an exhausted lane (>= 99% used) is skipped; `require_validation` lanes carry no work until one small validation
workload has succeeded; a lane that does not serve the tier is skipped. **Metered lanes are refused unless `allow_metered` is set; there is no silent fall-through to paid billing.**
Enable for the router with `"economic_routing": true` in router.json (off by default; lanes missing from resources.json keep the policy author's order). Routing is
evaluated per new task: running jobs are never interrupted and no work is re-dispatched.

The Allocator (`interrupts.Allocator(econ=..., lanes={tier: [accounts]})`) consults the same view: it picks the cheapest adequate lane, returns an explicit "continue" when
no lane is usable, and lowers the bar for deeper independent review when prepaid capacity is in perishable surplus.

## Limits stated plainly
* Reference prices are list prices from a dated table (`DEFAULT_PRICES`, overridable); unknown models are `unavailable`, not zero.
* Claude allowance percentage is not observable locally. Token counts are not converted into allowance consumed.
* Direct agent usage appears as such; it is only attributed to TaskRail when a receipt, ledger row or session link says so.
* Allowance windows for providers without telemetry rely on an maintainer rule (`estimated`) or are unavailable.
