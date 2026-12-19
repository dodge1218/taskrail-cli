# NOTE-migration: Migrating legacy customer data

**Date:** 2026-03-09
**Attendees:** Priya, Tomasz, Dahlia, Mei (notes by Tomasz)
**Status:** Draft, for discussion

## Background

We're moving customer and invoice records from the old billing spreadsheet export and the v0 JSON dumps into the current `ledgerkit` models. The goal for this sprint is a one-off importer script, not a permanent compatibility layer. Once the importer has run on staging and the totals match, we retire the old files.

Scope covers three things: customer profiles, historical invoices with their line items, and payment terms. Tax and discount history is out of scope unless a customer disputes an old invoice.

## Discussion

**Money and currency.** Priya raised the first problem. The old export stored some amounts as formatted strings with currency symbols, and a few rows used a comma as the decimal separator because they came from a regional sheet. The `money` module should parse these, but we agreed nobody trusts the parser until we've diffed the totals. Dahlia wants every imported invoice total compared against the original total from the source, not just spot-checked. She's right, and we'll script it.

**Currency codes.** Some legacy records have codes that aren't in our `currency` table, including a few that look like typos. Mei thinks we should map them by hand and log every substitution. Tomasz would rather fail the row and collect failures in a review file. We didn't fully settle this. Current plan: fail loudly by default, with an explicit mapping file that someone signs off on.

**Dates.** The `dates` module handles the old `DD/MM` strings badly, and some rows have no year at all because the spreadsheet relied on the sheet name. Nobody wants to guess. Rows with ambiguous dates go to the review file.

**Tax and discounts.** We will not recompute tax on historical invoices. The stored tax amounts get copied as-is into the imported records, flagged as `legacy`. Recomputing would change totals that customers already paid, which is a non-starter. Tomasz noted that `discounts` has no concept of a legacy flag, so we'll keep that metadata in the importer's own output, not in the library.

**Config.** Mei wants the importer to read its settings from `config` so staging and production can differ without code changes. Agreed, as long as the importer doesn't write to production without an explicit flag.

## Open questions

- Who signs off on the currency mapping file? Priya suggested finance; nobody has asked them yet.
- Do we keep the v0 JSON dumps after cutover, or archive them? Dahlia says archive, Tomasz says delete. Not decided.
- Should the review file be CSV or JSON? Low stakes, but someone has to pick.

## Action items

- **Tomasz:** draft the importer skeleton and the review-file writer by Friday.
- **Dahlia:** write the total-diff script that compares source and imported totals per invoice.
- **Mei:** draft the currency mapping file and send it to finance.
- **Priya:** collect five real ambiguous-date rows from the sheet so we can test the review path.

## Next steps

We'll run the importer on a staging copy next week. Nothing goes to production until the diff script reports zero unexplained mismatches. Revisit the open questions at the next sync.
