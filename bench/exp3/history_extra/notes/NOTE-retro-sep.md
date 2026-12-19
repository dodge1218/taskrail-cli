# NOTE-retro-sep: ledgerkit September Retrospective

**Date:** 2026-09-30
**Attendees:** Priya (lead), Tomasz, Dana, Kwame
**Scribe:** Dana
**Format:** 45 min, async pre-read in the team channel

## What went well

- The `money` refactor landed without breaking callers. Tomasz pointed out that most of the churn was in tests, not library code, which made review faster than we expected.
- `export` now has a round-trip test for every output format. Kwame caught two places where field order changed between runs, and both are fixed.
- Dana's pass on `dates` removed the last of the ad hoc timezone handling. Nobody has reported a date-related bug since.
- We closed out most of the backlog that had been sitting since July. The board looks much cleaner.

## What didn't go well

- `discounts` and `tax` still disagree about when rounding happens. Priya found this while reviewing an invoice example for the docs, and nobody on the team could say with confidence which behavior was intended. We agreed this needs a written decision before anyone touches either module again.
- The `currency` module has a fallback path that nobody remembers adding. Tomasz thinks it came in with an early contributor's patch. We spent longer than we should have tracing it.
- Two PRs sat in review for over a week because both reviewers assumed the other one would pick them up. We don't have a real problem with the process, but we do need to be less polite about asking for reviews.
- `config` loading still silently ignores unknown keys. That has bitten us twice this month, and it is still not fixed.

## Discussion

Priya asked whether we should split `tax` into jurisdiction-specific helpers. Tomasz was against it for now. His view is that the current single module is fine until we have a concrete second consumer, and splitting it early would just multiply the places where rounding can go wrong. Kwame agreed but wants a note in the module docstring so the next person does not have to rediscover the reasoning. Nobody objected.

Dana raised whether `invoice` should expose a serialization hook directly instead of relying on `export` to reach into its internals. This turned into a longer conversation than planned. We did not reach a decision. Dana will write up the two options with the trade-offs and post them for async comment.

There was a brief tangent about whether we should keep stdlib-only as a hard constraint. Everyone agrees it is a core property of the project and nobody wants to give it up. Kwame said it is worth stating plainly in the README so new contributors know it up front.

## Action items

- **Priya:** Draft a decision record on rounding order across `discounts` and `tax`. Circulate before the next sync.
- **Tomasz:** Trace the `currency` fallback path and document what it does, or remove it if nothing depends on it.
- **Kwame:** Add a warning or error for unknown keys in `config`. Open the PR this week.
- **Dana:** Write up the `invoice` serialization options for async review.
- **All:** Reviews get a same-day acknowledgment, even if the review itself takes longer.

## Next retro

We agreed to keep the same format for October. Priya suggested adding a short "things we decided not to do" section, since several items this month came up again because nobody recorded why they were deferred.
