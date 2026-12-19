# NOTE-retro-nov: NOTE-retro-nov

**Status:** Final (reviewed at the 2026-12-03 sync)
**Authors:** Priya Raman, with input from Tomasz Lindqvist and Deepa Okafor
**Scope:** ledgerkit work from 2026-11-02 through 2026-11-27

## Context

November was a mid-sized month. We shipped the rounding-mode option in `money`, tightened the currency exponent table in `currency`, and got the first pass of CSV export into `export` merged. We also spent a fair amount of time chasing test instability, which is the main reason this note exists.

This retro is blameless. It covers what worked, what slowed us down, and what we plan to try in December.

## What went well

- **Rounding work landed cleanly.** Tomasz wrote the half-even and half-up paths in `money` behind the same interface, and the property tests he added caught two edge cases in `tax` before release.
- **Export scaffolding.** Deepa split the writer from the formatter in `export`, so adding a format no longer touches invoice assembly. Two contributors outside the core group sent patches this month, which is a first for us.
- **Docs kept pace.** Every merged PR that changed a public function also changed its docstring. Nobody had to be reminded.

## What slowed us down

### Flaky date tests

The `dates` tests failed roughly once in every twelve CI runs during the second half of the month. Almost all failures traced back to tests that read the wall clock. Two tests compared a generated due date against `date.today()` and failed whenever the run crossed midnight UTC. One used a fixed fixture that assumed a 30-day month, which broke around month-end.

Priya's first guess was a timezone issue in the runner image. It was not. The real problem was that `dates` had no injectable clock, so tests had no way to pin "now."

### Slow reviews

Median time from "ready for review" to first review comment was about two working days in November, up from under one in October. Most of the delay was on large PRs touching `invoice` and `tax` at once. Reviewers kept deferring them because they needed a long uninterrupted block to read them properly.

## Discussion

Deepa argued that the date flakiness was really a design gap and that patching individual tests would only hide it. Tomasz agreed but worried that changing `dates` signatures would ripple into `invoice` and `config`. We did not fully resolve that.

On reviews, there was broad agreement that PRs over a certain size should be split, but no one wanted to write a size rule yet. We would rather see how the split-by-default habit works for a few weeks first.

## Alternatives considered

- **Freezing time with a third-party library.** Rejected. We are stdlib-only, and the dependency is not worth it for a few tests.
- **Retrying flaky date tests in CI.** Rejected. It would hide the underlying clock dependency and make real regressions harder to see.
- **Rotating a dedicated reviewer.** Considered and parked. It may help, but it concentrates load on one person.

## Action items

1. Add an optional `now` parameter to the `dates` functions that currently read the clock, defaulting to the current time. Owner: Deepa.
2. Convert the month-end and midnight-sensitive tests to use fixed dates. Owner: Tomasz.
3. Try a trial of smaller PRs for `invoice` and `tax` changes, and revisit review latency at the 2026-12-17 sync. Owner: Priya.
