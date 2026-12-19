# NOTE-planning-q4: NOTE-planning-q4

**Status:** Draft, for discussion
**Date:** 2026-10-07
**Attendees:** Priya, Tomasz, Dara, Mireille, Kofi (notes)

## Context

We met to set rough priorities for the Q4 work on ledgerkit. The backlog has grown faster than we can clear it, and three items keep coming up in issues and in emails from downstream users: regional support, currency handling, and the columns the export module writes. This note records what we talked about and who said they would look at what. Nothing here is a decision yet; treat the ownership lines as proposals until we confirm them in the next sync.

## Discussion

**Regions.** Tomasz opened by pointing out that the tax module only really covers the rules we wrote for two regions, and that the dates module assumes a single fiscal calendar. Dara said two users have asked for a second fiscal calendar, but neither has sent sample invoices, so we don't yet know whether the change is a config option or a larger refactor. Mireille thought the config module should carry the region choice rather than the invoice module, since invoice is already doing too much. No one disagreed, but no one committed either.

**Currency.** Priya raised rounding. The money module rounds per line item today, and a user reported totals that differ by a cent from the sum of their lines. She wants to know whether we should keep per-line rounding, move to rounding at the total, or make it configurable. Kofi noted that the currency module has a short list of symbols and no minor-unit data beyond what's hardcoded, so any change there touches more than rounding. We agreed the rounding question needs a written comparison before anyone writes code.

**Export columns.** Dara said the CSV export has grown ad hoc columns, and two downstream scripts break when a column moves. She proposed freezing column order and adding new columns only at the end. Tomasz was unsure whether anything in the test suite depends on current positions. Mireille asked whether we should version the export format instead, which would be more work but would avoid the question.

## Alternatives considered

- **Region support as plugins versus built-in tables.** Plugins keep the core small but add a loading path we have never tested. Built-in tables are simpler and match how tax already works.
- **Rounding at line versus total.** Total rounding matches what most accounting packages show, but changes existing output for everyone. A flag would avoid that, at the cost of two code paths to maintain.
- **Export freeze versus versioned format.** Freezing is cheap now. Versioning is cleaner long term but needs a migration note for current users.

## Proposed owners (not yet confirmed)

- Tomasz: tax and dates, region scoping, draft comparison of fiscal calendars.
- Priya: money rounding comparison, with a short write-up of the cent-difference report.
- Dara: export column audit and a list of downstream consumers we know about.
- Mireille: config placement for region and rounding options.
- Kofi: currency module review and a check on what the invoice module imports from the others.

## Open questions

- Do we have enough real user samples to design a second fiscal calendar, or should we wait?
- Is breaking the export column order acceptable in a minor release, or does it wait for a major one?
- Who is the contact for the user who reported the cent difference?

Next sync is after the comparison notes are posted. Please add anything missing to the thread before then.
