# TaskRail impact accounting: methodology, privacy and consent

Code: `taskrail/impact.py` (local), `taskrail/community.py` (aggregation logic, local preview only). Tests:
`tests/test_impact.py`.

## Local ledger
- **Location:** `~/.taskrail/impact/`, or the folder set in `TASKRAIL_IMPACT_HOME`.
- **Receipts:** `receipts.jsonl` is append-only and written with one fsync'd line per revision.
  - If a write is interrupted, a torn line is skipped and the next write starts on a fresh line.
  - The newest revision of a `receipt_id` wins, and a `withdraw` line removes a receipt.
  - Configuration is written atomically: temporary file, fsync, then replace.
- **Receipt identity is stable:**
  - A ledger row's own id becomes the usage receipt id.
  - A saving's source key becomes the saving receipt id.
  - Re-imports, a second machine importing the same ledger, report regeneration, cadence changes and upgrades
    therefore never create new identities.
- **Survives restarts and upgrades:** state is rebuilt from disk on every run, and unknown configuration keys are kept.

## What counts as a saving
- **Resource use is not a saving.**
- **A saving receipt** records:
  - baseline, actual and overhead USD;
  - `net = baseline - actual - overhead`, with overhead counted once and never also inside actual;
  - method, baseline version, accounting boundary, outcomes and limitations.
- **Evidence classes:**
  - **verified:** a matched comparison, with acceptance decided by deterministic checks.
  - **estimated:** a user-approved baseline ratio taken from a matched comparison and applied to TaskRail-managed
    worker spend. It is off by default.
  - **manual:** self-reported. It is never verified and never in the headline.
- **Money kinds are never added together:**
  - `actual`: cash billed;
  - `modeled`: API list-price equivalent;
  - `subscription`: quota, which is not converted to cash.
- **Negative savings are kept.**

## ASRR (annualized savings run rate)
- **Formula:** `ASRR = net savings in the window / covered days × 365`.
- **Covered days** start no earlier than the first saving, so a new user is not annualized over days before they
  started.
- **Windows:** trailing 7, 30 and 90 days. A result is labelled preliminary under 30 covered days.
- **Example:** $1,000 over 7 days gives about $52,143 a year. A further $1,200 the next week gives about $57,357 over
  14 days, while the cumulative total stays $2,200.
- **ASRR is never added to cumulative savings.**

## Reporting periods and deduplication
- **Periods:** half-open `[start, end)` in UTC dates. Only complete periods are reported automatically.
- **Only new or changed receipts are sent.** A changed receipt goes as its next revision, which supersedes the old one.
- **Aggregation counts unique `receipt_id`s:**
  - weekly then monthly reports over the same weeks count $4,800 once (tested);
  - a retry or replay of the same report is acknowledged as a duplicate;
  - the same report id and revision with different content is rejected.
- **Same receipt, different identity:**
  - with identical content (an organization and its member, or two machines), it is counted once;
  - with different content, it is a conflict: the first stays, a flag is raised and nothing is added.
- **Worker-only and end-to-end savings of one activity must share a receipt id.** The later one supersedes the
  earlier; they are never both added (tested).
- **Manual aggregates have no receipts,** so an overlapping manual period from the same identity is flagged as
  ambiguous and excluded.
- **Limitation:** unlinked installations of one person cannot be detected, and no device fingerprinting is used to try.

## Retention (cadence-aware, counted from the end of the last covered period)
| cadence | active up to | stale up to | inactive after |
|---|---|---|---|
| weekly | 14 days | 35 days | 35 days |
| monthly | 45 days | 75 days | 75 days |
| once / manual | 30 days | 60 days | 60 days |

- Only active identities contribute to the community ASRR.
- History stays unless it is withdrawn or deleted.
- A new report reactivates an identity.
- "Inactive" means it stopped reporting, not that it stopped saving.

## Headline and target
- **Headline:** receipt-backed (verified and estimated) net savings in `actual` plus `modeled` USD. The actual and
  modeled parts are always shown separately. Manual and subscription amounts are shown, but not in the headline.
  - **Owner decision (2026-12-21):** defensible modeled net savings count toward the estimated computational-impact
    target. The public headline is labelled "receipt-backed net savings: actual money plus API list-price
    equivalent", never "money saved".
  - **No double counting of one activity:** a saving's receipt id comes from its activity key, not its money kind, so
    re-recording the same activity as `actual` replaces the `modeled` figure instead of adding to it (tested).
  - **Annualized run rates (ASRR) are never added to cumulative savings.**
- **Target:** $200M by 2030-12-31. It is a target, not a result.

## Forecast
- **Scenarios:** three (conservative, base and aggressive).
  - Each starts from the active ASRR, with monthly growth that decays by a half-life (adoption saturation) and an
    annual decline in inference prices.
  - There is no indefinite exponential growth.
- **Snapshots** are stored once per day so forecasting accuracy can be scored later.
- **Every assumption** is written into the output.

## Integrity
- **Checks:**
  - schema check;
  - `net = baseline - actual - overhead` to within $0.01;
  - idempotency by report id and revision;
  - replay and tamper rejection;
  - 20 reports per identity per day;
  - authentication: the hash of a secret registered with the first report;
  - corrections and deletion require that secret.
- **Implausible items** (over $5,000 net per day) are held for review and not counted.
- **Schema validation is not independent verification** of the claimed savings.

## Privacy and consent
- **Off by default** (`consent: private`). Nothing is activated by installing or upgrading.
- **"Once"** is a single approval and is never stored as standing consent.
- **Weekly and monthly** are standing consent for complete periods. Later reports need no prompt, and
  `--share private` stops them.
- **No reporting endpoint exists.** Approved reports wait in `outbox/` and nothing is transmitted. If an endpoint is
  configured later, sending is a bounded-retry POST with an idempotency key. It never blocks TaskRail and makes no
  model call.
- **Sent:**
  - receipt ids (random hashes), periods and USD amounts;
  - evidence class, money kind, method and TaskRail version;
  - installation id, optional reporter id and a hash of the local secret.
- **Never sent:** prompts, code, conversation text, file paths, hostnames, usernames, credentials, API keys and
  repository names.
- **Categories:** users can exclude categories (`--exclude`), withdraw receipts and delete their identity. Deletion is
  authenticated.
