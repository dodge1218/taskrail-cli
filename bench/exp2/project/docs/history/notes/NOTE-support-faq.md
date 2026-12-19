# NOTE-support-faq: NOTE-support-faq

**Author:** Priya
**Reviewers:** Tomasz, Keisha
**Date:** 2026-03-09
**Status:** Draft, open for comments until the next support sync

## Why this exists

Support has been pulling the same few questions out of ledgerkit tickets for weeks. Rather than answer each one from scratch, I went through the last quarter's tickets and collected the recurring questions about invoices and exports, with short answers and pointers to the code. This is not a spec. If an answer here disagrees with the code or the tests, the code wins, and please tell me so I can fix the note.

## Recurring questions

**"Why does my invoice total differ from the sum of the line items?"**
Usually this is rounding. Tax is computed in the `tax` module and totals are assembled in `invoice`, so the order of rounding matters. Support should ask for the tax rate and whether the invoice used discounts before tax or after. Both are configurable through `config`, and the default was chosen to match the most common regional practice, not to be universally correct.

**"Why is a discount not applied to one line?"**
Discounts in `discounts` are attached at the line or invoice level. A line-level discount does not apply to an invoice-level code unless the invoice was built with the stacking option turned on. Ask which level the code was registered at before assuming a bug.

**"My CSV export has different currency formatting than the PDF."**
Expected. `export` writes raw amounts and currency codes. Display formatting lives in `currency` and is applied only when rendering. If a customer needs symbols in the CSV, they should format the values in their own pipeline.

**"Dates in my export are off by a day."**
Check the timezone the invoice was created in. `dates` stores the issue date as given and does not convert it on export. Most of these tickets came from customers who created invoices late in the evening in one zone and exported from another.

**"Can I re-export an old invoice exactly as it was issued?"**
Yes, if the config at issue time is retained. We do not currently snapshot config into the invoice record. This is the most common gap and is covered under open questions below.

## Discussion

Tomasz argued that the FAQ should link to the config reference for every answer, to stop support from paraphrasing defaults that might change. I agree for anything touching rounding or discounts. Keisha thinks customers will not read that far and wants the short answers first. We have settled on short answers with a link under each.

## Alternatives considered

- **A generated FAQ from ticket tags.** Rejected for now. Tags are inconsistent and the output would read poorly.
- **Moving this into the public docs.** Deferred. Several answers depend on internal behavior that we have not promised externally.
- **Adding a config snapshot to every invoice.** Still under consideration; see below.

## Open questions

1. Should invoices record the config in effect at issue time?
2. Do we publish the rounding defaults in the public docs?
3. Who owns updating this note when the export format changes?

Please comment inline. I will merge revisions on Friday.
