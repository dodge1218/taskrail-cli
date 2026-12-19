# NOTE-training: Support Staff Session, ledgerkit Basics

**Date:** Tuesday 14 April 2026
**Attendees:** Priya (facilitator), Tomasz, Destiny, Kofi, Lena (new starter)
**Notes by:** Priya

---

## Purpose

Support keeps getting the same handful of questions about invoices that come out wrong, and most of them are not bugs. The goal of this session was to give support staff enough of a map of the library that they can tell "working as configured" from "actually broken" before escalating to engineering.

## Module walkthrough

Priya went through the modules in the order a typical invoice touches them:

- **money**: all arithmetic on amounts goes through here. Lena asked why we don't just use floats. Priya's answer: the short version is that floating point drift shows up as one-cent complaints, and that's the thing we are avoiding. Don't go deeper than that with customers.
- **currency**: holds currency metadata. When a customer says "the symbol is wrong," check this module and the config before anything else.
- **tax**: tax calculation. Most tax tickets are really questions about which rule was applied, not about the arithmetic. Ask the customer which jurisdiction and which config profile they are on.
- **discounts**: order of operations matters. Kofi pointed out that a discount applied before tax and one applied after give different totals, and that this is documented in the module docstring, not in the README. Tomasz will move that note into the README.
- **dates**: due dates and issue dates. Several "invoice is overdue" tickets turned out to be timezone or date-only confusion on the customer side.
- **invoice**: the aggregate. Totals are derived, so if a total looks wrong, ask for the line items first, not the total.
- **export**: output formats. Destiny flagged that the CSV export has been the source of most "my accountant can't open this" tickets. Nobody has written a proper troubleshooting guide for it yet.
- **config**: this is where most surprises come from. Config is loaded once per process, so a customer who changed a setting and didn't restart will see old behaviour. We agreed this should be the first thing to ask.

## Triage discussion

Destiny asked how to decide when to escalate. The group settled on a rough approach rather than a checklist:

1. Reproduce with the customer's inputs in a scratch script, not production data.
2. Check config, since the answer is usually there.
3. If the output differs from what the docs describe, escalate with the minimal reproduction attached.
4. If the output matches the docs but the customer disagrees with the docs, that's a documentation or expectations conversation, and it goes to Priya.

Kofi noted that we still don't have a shared place for known-good reproduction scripts. Lena offered to start a folder for them.

## Actions

- **Tomasz:** move the discount ordering note into the README and link it from the discounts docstring.
- **Destiny:** draft a short troubleshooting page for CSV export, covering the common accountant complaints.
- **Lena:** create the reproduction scripts folder and add two examples from recent tickets.
- **Priya:** add "check config and restart" as step one in the support runbook.
- **Kofi:** review the dates module for the timezone questions and report back.

## Closing

Session ran about fifty minutes. Lena said the module map made the codebase feel much less intimidating. Next session in two weeks, focused on reading invoice tests as documentation.
