# NOTE-onboarding: NOTE-onboarding

**Author:** Priya Raman
**Date:** 2026-03-09
**Status:** Draft, open for comments until the next team sync

## Context

New people keep asking the same four questions in their first week: how to set up, how to run the tests, where things live, and how reviews work here. This note collects the answers in one place. It is a guide, not a policy. If something here is out of date, fix it in the same PR you're working on.

## Environment

`ledgerkit` has no third-party runtime dependencies. It is stdlib only, so a clone of the repo and a Python interpreter are enough to start. We don't ship a lockfile or a Makefile. Most people use a plain virtualenv, but nothing in the repo requires one.

The modules are small and fairly independent:

- `money` holds the amount type and rounding helpers.
- `tax`, `discounts`, and `currency` hold the calculation logic.
- `dates` handles due dates and period arithmetic.
- `invoice` assembles the other pieces into a document.
- `export` renders invoices, and `config` loads settings.

If you're new to the codebase, reading `money` and then `invoice` gives you most of the mental model.

## Running the tests

Tests use the standard library `unittest` runner and live under `tests/`. From the repo root, run the discovery command in the README. Failures in `tests/test_money.py` often point to rounding changes that ripple into `tax` and `invoice`, so start there if something looks odd.

Some tests compare rendered output in `export` against fixture files. If you change formatting on purpose, regenerate the fixtures and say so in the commit message so the diff is easy to review.

## Review etiquette

Our reviews are informal. A few habits that have worked:

- Say what you checked, not only what you didn't like. "I traced the rounding path through `tax` and it looks right" is more useful than a bare approval.
- Mark nits as nits. Reviewers should be able to tell a blocking concern from a style preference.
- When a change touches money arithmetic, ask for a second pair of eyes even if the diff is small. Rounding bugs are quiet.
- Authors: link the issue or the discussion that motivated the change. Future readers will wonder why.

## Discussion

Ravi asked whether we should add a contributor checklist. Lena felt a checklist would encourage people to tick boxes instead of thinking. We agreed to keep this as prose for now and revisit if new people keep missing the same steps.

## Alternatives considered

- **A `CONTRIBUTING.md` with rules.** Rejected for now. The team is small, and rules written before we know the pain points tend to be wrong.
- **A recorded walkthrough.** Useful, but it goes stale quickly. We may record one later once the module layout settles.
- **Pinning a dev toolchain.** Not needed, since the runtime has no dependencies. Revisit if a linter is added.

## Open questions

- Should `export` fixtures live next to their tests or in a shared directory?
- Who owns the onboarding doc going forward? Priya is volunteering for the next quarter.
