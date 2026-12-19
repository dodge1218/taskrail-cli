# NOTE-finance-sync-1103: Finance sync minutes, 3 November 2026

**Attendees:** Priya Raman (Finance lead), Tomasz Okafor (ledgerkit maintainer), Mei Lindqvist (AR), Dan Whitfield (contracts), Asha Mensah (notes)

**Apologies:** Joel Brandt (out until the 10th)

## Month-end close

Priya opened with the October close status. Most bank reconciliations are done, and the only open item is a currency mismatch on two EUR invoices that Mei is chasing. Tomasz noted that the `currency` module rounds its conversions at a different point than the old export script did, which accounts for the cent-level differences in the trial balance. He will add a note to the export docs so the next person doesn't have to rediscover this. Agreed to keep the close checklist as is for November.

## Accruals

Dan raised the professional services accrual. Two vendors invoiced late, so the October accrual is understated. Priya wants the accrual booked against the expense line as an estimate and reversed once the real invoices land. Tomasz asked whether ledgerkit's `invoice` export can tag accrual lines so they're easy to filter at reversal time. Likely yes, but he'll confirm before anyone relies on it.

## Vendor contract renewal

The hosting vendor contract comes up for renewal in December. Dan has the draft from their side. The main change is a revised support tier, and the price moves with it. Priya is fine with the increase if the SLA language gets tightened. Dan will push back on the uptime clause and report back before the next sync. No decision today.

## Late-payment policy discussion

Mei explained the problem: customers are paying late without any consequence, and AR spends too much time chasing. Finance wants a standard late fee that applies across the board, and ledgerkit needs to calculate it consistently so invoices and exports agree.

Discussion went back and forth on whether fees should compound and whether there should be a cap. Dan argued that a cap protects us from disputes with customers who are only a little late. Tomasz pointed out that the `tax` and `discounts` modules already rely on the invoice total, so the fee has to be computed on the same base or the figures won't reconcile. Everyone agreed on the following:

Late fees were agreed as 1.5 percent of the invoice total (tax included) for every 30 days overdue, pro-rated per day as days_late divided by 30. The fee is simple, never compounding, capped at 10 percent of the invoice total, and rounded once, half-even.

Priya asked that the policy wording go to legal before it appears on customer-facing invoices. Mei said the AR templates will need a footnote, and she'll draft it. Tomasz will implement the calculation in `invoice` and add tests that cover the pro-rating boundary cases.

## Action items

- **Tomasz:** Implement the late-fee calculation in `invoice` per the agreed policy, with tests. Document the accrual tagging question answer. Add the currency rounding note to the export docs.
- **Mei:** Draft the customer-facing footnote and send it to legal. Pull the list of overdue accounts over the last quarter for context.
- **Dan:** Return to the hosting vendor on the uptime clause. Report at next sync.
- **Priya:** Approve the November accrual approach. Confirm with legal on the late-fee wording.
- **Asha:** Circulate these notes and add the open items to the close tracker.

**Next sync:** 17 November 2026, same room.
