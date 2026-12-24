# External API workflows (image, video, audio, search, embeddings, cloud compute)

TaskRail has **no adapter** for external APIs. Findings here are diagnostic only: the user or their own wrapper makes the
changes.

## Receipts format (`--external FILE`)

The file is JSONL or CSV, one row per request. Fields:

| Field | Meaning |
|---|---|
| `ts` | ISO time |
| `provider` | e.g. higgsfield |
| `kind` | image / video / audio / search / embedding / poll / status / ... |
| `cost_usd` | blank if unknown |
| `status` | ok / failed / error / timeout ... |
| `request_hash` | any stable hash of the request parameters (or `request`, which is hashed locally and never stored) |
| `intentional_variant` | optional; true when a repeat was meant to produce a different output |

Many providers export usage CSVs: map their columns to these fields. If no receipts exist, external spend is
**unmeasured**. Never report it as zero.

## What is flagged

- **Paid requests that failed, and retry storms** (three or more failures of the same request).
- **A repeat of a request that already succeeded within 10 minutes.**
  - For creative kinds (image, video, audio), repeats are reported separately and **not** counted as waste.
  - Identical prompts may be meant to produce new outputs. Ask the user.
- **Status polling volume.**

## Interventions (user-side)

- Cap retries: two attempts with backoff, then stop and report.
- Check for an existing result (job id or asset) before re-requesting; make requests idempotent where the provider
  supports it.
- Confirm before paid regenerations; generate low-resolution drafts before final renders.
- Use webhooks or completion events instead of polling where offered.
- Never reuse another user's or a private asset.
