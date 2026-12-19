# NOTE-standup-w42: Standup notes, week 42 (12-16 Oct 2026)

**Attendees:** Priya, Tomasz, Dana, Kofi (Kofi dialed in Tuesday)
**Format:** Async notes posted in #ledgerkit-dev. Standup is 15 min, and anything longer goes to a thread.

---

## Mon 12 Oct

**Priya**
- Picked up the `export` refactor. The CSV writer and the JSON writer still duplicate the header-building logic, so she's pulling it into a shared helper.
- Asked whether anyone still uses the old `export.to_legacy()` path. Nobody claimed it. Dana thinks one downstream script at her last client does, so we're leaving it alone until we check.

**Tomasz**
- Finished the first pass on `discounts`. Percentage and fixed-amount discounts now go through one code path. He wants a review before merging because the ordering of discount application against tax is still a judgment call.
- Raised the question of whether discounts should apply before or after `tax` runs. We agreed to write this down in the module docstring instead of deciding it in standup.

**Dana**
- Working on `dates` and the fiscal-calendar helpers. Half the bugs in the backlog are timezone-adjacent, and she's been reading the `datetime` docs again. Her note: "stdlib only means I have to actually understand zoneinfo."

---

## Tue 13 Oct

**Kofi** (remote)
- Looked at `currency` and the exchange-rate lookup. Current behavior is fine for the tests we have, but the test fixtures are older than the rest of the suite. He'll refresh them this week.
- Noticed `config` loads environment overrides in a different order than the docs describe. Filed as a bug, not yet triaged.

**Priya**
- Export helper is merged. Diff is smaller than expected.
- Still unsure whether `money` should expose a `__format__` hook or keep formatting in `export`. Tomasz prefers keeping `money` free of presentation logic. Priya isn't convinced. Parked.

---

## Wed 14 Oct

**Tomasz**
- Discount review done. Two comments, both about naming. The ordering question is answered in the docstring now.
- Wants to add more cases to the `invoice` integration tests that combine discounts with multiple tax lines. Dana offered to write the fixtures.

**Dana**
- Fiscal-calendar helper works for the calendars we currently support. It doesn't handle the case where a period straddles a configuration change. She opened an issue and tagged it "later."

**Kofi**
- Refreshed the currency fixtures. Three of them were stale and one referenced a currency code that was renamed. Tests green.

---

## Thu 15 Oct

**Priya**
- Nothing blocking. Writing the changelog entry for the export changes.

**Tomasz**
- Blocked on nothing. Taking the `tax` module's README rewrite since nobody else has touched it.

**Dana**
- Asked the group whether we want to keep `config` as a single module or split out environment handling. Short thread, no decision. Revisit next week.

---

## Action items
- [ ] Priya: check with Dana's former client about `export.to_legacy()` usage
- [ ] Tomasz: document discount-vs-tax ordering in the `discounts` docstring (done Wed)
- [ ] Dana: fixtures for combined discount and multi-tax invoices, with Tomasz
- [ ] Kofi: triage the `config` override-order bug
- [ ] Everyone: revisit `config` split and `money` formatting next standup

**Next standup:** Mon 19 Oct, same channel.
