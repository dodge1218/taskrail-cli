# NOTE-standup-w47: Standup notes, week 47 (2026)

**Date range:** Mon 16 Nov to Fri 20 Nov 2026
**Attendees:** Priya, Tomasz, Dele, Amara (async notes from Wen)
**Format:** Async-first, with a short call Wed and Fri

---

## Mon 16 Nov

**Priya**
- Picked up the `export` refactor. The CSV writer and the JSON writer still share too much code, so I'm splitting the shared bits into a private helper. No behaviour change intended.
- Reviewing the open PR for `currency` lookups. Looks fine except for the fallback path, which I've left a comment on.

**Tomasz**
- Still chasing the discount stacking issue. A percentage discount applied after a fixed one gives a different total than the reverse order. We need to decide which order is the documented one before touching code.
- Asked for a product call on this in the channel. No answer yet.

**Dele**
- `config` loader now reads environment overrides. Tests pass on Python 3.10 and newer. Haven't checked older interpreters.

---

## Wed 18 Nov

**Amara** (async)
- Tax module: the per-line versus per-invoice rounding question came up again in a customer email. I've written up the two options with examples and put them in the team wiki. Nobody has decided yet, and I don't want to decide it by accident in a patch.

**Tomasz**
- Agreed the discount order needs a decision first. Suggested we write it down in `discounts` docstrings once settled, so the behaviour is visible without reading the tests.
- Side note: the test for negative line items is flaky on Windows because of a path issue in the fixtures. Dele, can you look?

**Dele**
- Yes, I'll take the fixture paths. Should be a small fix.

**Priya**
- Heads up that the `dates` helpers still assume the invoice date is always supplied. Someone passing `None` gets an unhelpful traceback. Not urgent, but worth a ticket.

---

## Fri 20 Nov

**Wen** (async, out Monday)
- Reviewed the invoice numbering change. Looks good. Merging once the export tests are green.

**Group discussion**
- Rounding decision: still open. Amara to draft a short proposal for the next call and tag the two people who've asked for it.
- Discount order: Tomasz to ask the product side directly, and to get an answer in writing this time.
- Windows CI: fixed by Dele, merged.
- Dates `None` handling: ticket filed by Priya.

**Action items**
- [ ] Priya: finish export helper split, open PR by Tue.
- [ ] Tomasz: get discount-order decision from product.
- [ ] Amara: rounding proposal draft for next call.
- [ ] Dele: check config loader on older Python versions.
- [ ] Wen: merge invoice numbering change after export tests pass.

**Next standup:** Mon 23 Nov. Quiet week expected, since two of us are on leave Thursday.
