# NOTE-retro-oct: October Retrospective

**Date:** 2026-10-30
**Attendees:** Priya, Tomasz, Dana, Ravi (notes by Dana)
**Scope:** October work on ledgerkit (money, tax, discounts, invoice, export, dates, currency, config)

---

## Context

October was mostly about the export path and a long-running argument about where currency formatting should live. We kept the stdlib-only constraint throughout, which meant no shortcuts with third-party date or decimal libraries. Some of the friction this month came directly from that choice, and we talked about whether it's still the right call.

## What went well

- **The `discounts` refactor landed cleanly.** Tomasz split the stacking logic out of `invoice` so each discount rule is now a small, testable unit. Ravi said the new tests read like the spec, which he didn't expect.
- **`dates` edge-case tests.** Priya added fixtures for month-end and leap-day due dates. Two bugs were caught before any release.
- **Review turnaround** was good. Most PRs got a first pass within a day.

## What didn't go well

- **`export` drifted from `invoice`.** The CSV and JSON exporters each had their own idea of what a line item looks like. We found three places where a field was present in one and silently missing in the other. Nobody owned the shared shape.
- **Config loading surprised people.** `config` picks up overrides from the environment and from the file, and the precedence wasn't documented anywhere. Dana spent most of a day on a bug that turned out to be a stale env var on her own machine.
- **Currency work stalled.** The `currency` module has been waiting on a decision about minor-unit handling for three weeks. We kept deferring it, and that's now blocking the multi-currency export ticket.

## Discussion

Tomasz argued that `money` should own all formatting, including the currency symbol placement, so `currency` stays a pure lookup table. Priya disagreed; she thinks locale-specific display belongs in `export` where it's actually used. We didn't settle it. Ravi suggested writing both options up as a one-page comparison so we can decide async.

On stdlib-only: nobody wants to add a dependency, but the team agreed we're spending real time reimplementing things. We'll keep the rule and revisit it at the January planning if the cost keeps growing. Nobody proposed a change today.

Dana raised whether the README examples still match the current API. Two of them don't. Nobody was surprised.

## Action items

- **Priya:** Write a short doc on the shared line-item shape and propose an owner for it. Due next Friday.
- **Tomasz:** Add a precedence section to the `config` docs and a test that pins the current order.
- **Ravi:** One-page comparison of formatting ownership options (`money` vs `export`). Circulate before the next sync.
- **Dana:** Audit the README examples against the current API and fix the two that are out of date.
- **Team:** Make a call on minor-unit handling in `currency` at the next sync. Come prepared with an opinion, not just a question.

## Closing

Mood was positive overall. The discount work and the date fixes were real wins, and the export drift is the thing everyone agreed needs fixing first. Next retro is at the end of November.
