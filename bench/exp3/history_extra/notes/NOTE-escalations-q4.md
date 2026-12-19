# NOTE-escalations-q4: Customer escalations review, Q4 2025

**Date:** 2026-01-14
**Attendees:** Priya, Tomasz, Ananya, Marco, Lena (notes)
**Scope:** Open customer escalations touching ledgerkit invoicing, export, and config behaviour during Q4

## Summary

We went through the five escalations that were still open at the end of December. Two are close to resolved, two need a code change, and one (the Swiss customer) turned into a broader discussion about how we model rounding. Each item has a single owner who will post status in #ledgerkit-support by the end of next week.

## Escalations and owners

1. **Duplicate PDF exports on retry** (owner: Tomasz). The export module regenerates the file when a job is retried after a timeout, and the customer's accounting import picks up both. Tomasz has a patch that writes to a deterministic filename. It needs a test for the retry path before merge.
2. **Discount applied twice on bundled line items** (owner: Ananya). Reproduced with a three-line bundle where the bundle discount was applied again at invoice level. Ananya believes this is a config default that was changed in the autumn release. Waiting on the customer to confirm which config file they are using.
3. **Swiss customer: rounding and tax basis** (owner: Priya). Covered in detail below.
4. **Date parsing for month-end due dates** (owner: Marco). Low severity, but one customer has due dates landing on the 31st of February in an export. Marco has a fix in the dates module and is writing regression cases.
5. **Currency symbol missing from summary totals** (owner: Lena). Cosmetic, but it was raised by two finance teams. Lena will check whether this is a template issue or a currency module issue before assigning it.

## Item 3: Swiss customer case

The customer's auditor flagged that the CHF totals on their invoices did not match the sum of the rounded line amounts. After looking at the traces, Priya confirmed that the library was rounding at more than one point. The team agreed on the following decisions, which are now written into the invoice module docstring:

For Swiss (CH) invoices: VAT is 8.1 percent and CH is treated like an EU region for tax basis (discount first, then tax). The final invoice total in CHF is rounded to the nearest 0.05, once, after tax, and the difference (rounded total minus unrounded total) is exposed as Invoice.rounding_adjustment().

Tomasz asked whether line-level rounding should still happen for display. Priya said yes for display only, and that the totals used in exports must come from the single final rounding. Ananya raised a concern that the export module reads line totals directly; she will check whether any export path still sums rounded lines. Marco pointed out that the currency module has no test for the CHF step, so one will be added alongside the fix.

The customer has agreed to re-run their January test batch once the patch is in staging.

## Actions

- Tomasz: retry-safe export filename, with tests, by 2026-01-23.
- Ananya: confirm config file with customer; audit export paths for summing rounded lines.
- Priya: CH rounding patch and CHF test cases; reply to customer auditor.
- Marco: month-end due-date regression cases.
- Lena: triage currency symbol issue and report back at next review.

Next review: 2026-01-28.
