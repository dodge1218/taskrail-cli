# NOTE-design-review-b: Reporting module design review

**Date:** 2026-03-12
**Attendees:** Priya Raman, Tomasz Okafor, Del Haddad, Ines Moreau (notes)
**Scope:** Proposed `reporting` module, how it sits alongside `export`, `invoice`, and `dates`

---

## Context

Priya opened by restating the goal: customers keep asking for period summaries (totals by month, tax by rate, outstanding balances) and we currently make them write that aggregation themselves on top of `invoice` objects. The proposal is a `reporting` module that produces summaries from a collection of invoices without touching how invoices are stored or built.

Constraint reminder: ledgerkit stays stdlib-only. Nothing in this design should pull in a dependency, including for date handling or table formatting.

## Discussion

**Where does the aggregation logic live?** Tomasz wanted reporting to be a thin layer that calls into `tax` and `money` rather than recomputing anything. He was firm that report totals must match invoice totals to the cent, and the easiest way to guarantee that is to reuse the same rounding path. Del agreed but pointed out that `money` arithmetic on mixed currencies needs a decision first. For now the reporting functions will raise on mixed currencies within a single group and not attempt conversion. Ines asked whether that's a hard rule or a default; the group agreed it's the default for v1 and we'll revisit once `currency` has real conversion support.

**Grouping by period.** Priya proposed grouping by invoice issue date. Del raised the case of invoices issued in one period and paid in another, and asked whether "outstanding" should be a snapshot as of a given date or a live view. Nobody wanted to build a live view into v1. The agreed approach is that every report takes an explicit `as_of` date and computes state from that. That keeps reports reproducible, which matters for anyone reconciling against an export from last quarter.

**Export overlap.** Tomasz asked whether `export` already covers this. Short answer: no. `export` serialises individual invoices. Reporting produces derived rows. The two should share a row-formatting helper if one emerges, but we shouldn't force reporting output through the invoice export path.

**Discounts.** Brief discussion. Discount lines are already folded into invoice totals by the `discounts` module, so reporting should read the final figures and not try to reapply discounts. Del wants a test that fails if someone changes that.

**Config.** Should report output options (locale for number display, first day of week for weekly grouping) live in `config`? Ines thought yes, Priya thought it was premature. Left open.

## Decisions

1. `reporting` reads final invoice totals; it does not recompute discounts or tax.
2. Mixed-currency groups raise in v1. No implicit conversion.
3. All reports take an explicit `as_of` date.
4. Reporting does not route through `export`.
5. Config options for reports: deferred.

## Action items

- **Tomasz:** Draft the public function signatures for the summary and tax-by-rate reports, and circulate before Friday.
- **Del:** Write the regression test asserting report totals equal the sum of invoice totals for a fixture set.
- **Ines:** Check whether `dates` already has the helpers we need for period boundaries, and list any gaps.
- **Priya:** Ask two customers which reports they'd actually use first, so we don't build six of them.

## Parking lot

- Someone (Del, half joking) suggested a CSV writer "just for reports." Tabled until we know what the output shape is.
- Tomasz's coffee machine is still broken. Not a reporting issue, but it was discussed for longer than the currency question.

*Next review: after Tomasz's signatures are posted.*
