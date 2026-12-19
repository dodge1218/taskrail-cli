# NOTE-glossary: Billing terms used in tickets

**Maintainers:** Dara, Tomasz, Field (ops liaison)
**Last updated:** 2026-03-12
**Scope:** ledgerkit modules `money`, `tax`, `discounts`, `invoice`, `export`, `dates`, `currency`, `config`

Dara started this after the third ticket in a row came in where the reporter and the maintainer meant different things by "net" and "due." Nobody is wrong here; the words just get used loosely outside the code. This note is the shared vocabulary we point people to. If a term here disagrees with the code, the code wins and we fix this note.

## Terms

**Line item**
A single billable row on an invoice: description, quantity, unit price, and any line-level discount. Lives in `invoice`. Tickets often say "item" when they mean line item; ask which one.

**Subtotal**
Sum of line totals before discounts applied at the invoice level and before tax. Discounts on individual lines are already reflected in the line total.

**Discount (line vs. invoice)**
Line discounts come from `discounts` and attach to one line item. Invoice discounts apply to the subtotal. Order matters: we apply line discounts first, then the invoice-level one. Field has asked twice whether this is configurable. It is not yet; see open questions.

**Tax**
Computed by `tax` from the rate table and the tax category on each line. Tax is applied after discounts. Some tickets say "VAT" or "GST" when they mean a generic tax rate; `tax` does not distinguish jurisdictions by name.

**Net**
Amount excluding tax. Be careful: in some customer systems "net" means "net of a deposit" or "net of credits." When a ticket says net, ask what it is net of.

**Gross**
Amount including tax. Equals net plus tax for the same scope.

**Due date**
The date payment is expected, computed from the invoice issue date and the terms string via `dates`. Not the same as the date the invoice was exported.

**Terms (payment terms)**
The text or code describing when payment is due, for example "Net 30" or "On receipt." Stored in `config` defaults and overridable per invoice. Dara's point: we store it as an opaque string for display and parse only the day count where we need it.

**Currency and minor units**
Amounts are held in `money` as integers in the currency's minor unit. `currency` defines which codes are known and how many minor units each has. Rounding happens in `money`, not in exporters.

**Export**
The rendering step in `export`. Produces a document from a finalized invoice. Re-exporting an invoice does not change its totals.

**Finalized / draft**
A draft invoice can be edited. Finalizing freezes line items and totals. Tickets asking to "fix" a finalized invoice usually want a new invoice or a credit, not an edit.

**Credit note**
A negative invoice that reduces what a customer owes against a previous invoice. We do not yet model credit notes as first-class objects; they are currently plain invoices with negative totals. Tomasz thinks this will bite us.

## Open questions

- Should invoice-level discounts apply before or after tax in every jurisdiction? Current behaviour is before; nobody has confirmed this with a customer.
- Do we want a glossary entry for "statement"? Two tickets use it, and it is not in our code at all.
- Field wants "past due" defined. Dates module knows the due date but not today's date in the customer's zone. Parking this.

## Next steps

- Dara to link this note from the contributing guide.
- Tomasz to check the credit note wording with the two customers who raised it.
- Everyone: when you close a billing ticket, use these terms in the summary, or add a new entry here.
