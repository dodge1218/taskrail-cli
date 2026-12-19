# NOTE-budget: Infrastructure Budget Review

**Date:** 2026-03-12
**Attendees:** Priya (chair), Tomasz, Anaya, Dev
**Notes:** Anaya

## Context

Quarterly look at what we spend on running ledgerkit outside of engineering time. Mostly hosting for the docs site, CI runners, the package index mirror, and the couple of domains we still pay for. Nobody came in with a new ask, so this was mainly a review.

## Items discussed

### 1. CI runner spend

Tomasz pulled the usage report. Most of the spend is from the matrix job that runs the test suite across the supported Python versions. The job is stdlib-only, so it doesn't need heavy dependency installs, but it still spins up a fresh runner for every version on every push. Tomasz thinks the cost is mostly from people pushing small doc fixes that trigger the full matrix.

Dev said the path filter we talked about in January still isn't merged. He'll pick it up this sprint. Tomasz asked whether docs-only changes should skip the matrix entirely. Priya said yes, as long as the release workflow still runs the full matrix on tags.

### 2. Docs site hosting

The docs site costs very little, but it's still on a plan we picked when the project was smaller. Anaya asked whether we need the higher tier at all. Nobody could name a feature we're using from it. Agreed to downgrade and watch the build minutes for a month before deciding anything else.

### 3. Package index mirror

This is the one we argued about. The mirror exists because a couple of downstream users in restricted networks can't reach the public index directly. Dev doesn't think we have more than a handful of those users. Tomasz wants to keep it until we hear from them directly, since removing it would break installs with no warning. Anaya suggested posting a notice in the discussions board first. Left open until she's done that.

### 4. Domains

Two domains are registered that nobody remembers buying. One is the old project name. Priya will check the registrar account and see whether they're still auto-renewing. If they are and nothing points at them, we let them lapse at the next renewal.

## Decisions

- Downgrade the docs site hosting tier. Anaya owns this.
- Dev merges the docs-only path filter for CI this sprint.
- Keep the package index mirror for now. Anaya posts the discussion notice; we revisit at the next review.
- Priya audits the registrar account and reports back.

## Action items

| Owner | Item | Due |
|---|---|---|
| Dev | Merge docs-only path filter for CI | 2026-03-27 |
| Anaya | Downgrade docs hosting tier; post mirror notice | 2026-03-19 |
| Priya | Audit registrar account and domain renewals | 2026-03-20 |
| Tomasz | Check whether release workflow still runs full matrix on tags after the filter change | 2026-03-27 |

## Side notes

Tomasz mentioned that the export module tests take noticeably longer than the rest of the suite on the older Python versions, probably from the date formatting cases in `dates`. Not a budget problem yet, but it's inflating matrix time. He'll open an issue so it doesn't get lost.

Anaya asked if anyone still uses the `config` module's legacy environment-variable loading. Nobody was sure. Dev thinks it's only referenced in the old examples. Parked for the next planning session.

Next review: 2026-06-11.
