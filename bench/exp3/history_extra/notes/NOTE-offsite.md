# NOTE-offsite: ledgerkit team offsite summary

**Date:** 2026-03-12 (Thu) to 2026-03-13 (Fri)
**Location:** Lakeside cabin, plus a video link for Ines
**Attendees:** Dana (lead), Mateus, Priya, Kofi, Ines (remote)
**Notes by:** Priya

## Context

This was our first offsite since the export and currency work landed. The goal was to agree on what "done" means for the next stretch of work, and to clear out some long-running arguments that have been slowing reviews. Nothing here is final until it shows up as a ticket.

## 1. Module ownership

Dana proposed splitting ownership more explicitly across the eight modules (money, tax, discounts, invoice, export, dates, currency, config). Mateus pointed out that `money` and `currency` are so tightly coupled that splitting them creates more review ping-pong than it saves. We agreed to pair them under one owner, with Mateus as the default reviewer for both. Kofi asked that `config` stay owned by whoever touches the loader, since it has been the source of most surprise behavior reports.

## 2. The stdlib-only rule

This came up again, as it always does. Ines wants to add an optional dependency for PDF rendering in `export`. Kofi was firm that the core package must stay stdlib-only, and the group agreed. Ines can prototype the renderer as a separate package outside the core repo. We did not settle whether an optional extra is acceptable. Dana will raise it on the next design call and nobody should merge anything until then.

## 3. Rounding and tax behavior

Priya walked through the mismatch between line-level and invoice-level tax totals in `tax`. Most of the room agreed the current behavior is surprising, but no one wanted to change it without a clear spec from the people who file these invoices. Mateus will draft a short list of cases with expected outputs and circulate it. Until then, the existing tests stay as they are.

## 4. Dates and timezones

Kofi reported that `dates` still assumes the caller's local timezone in a few helpers. Ines suggested making the timezone explicit at the call site. There was broad support, but the group wants to see how many call sites this touches before deciding. Kofi will count them.

## 5. Chatter worth keeping

- Someone (it was Mateus) noted that the README example for `discounts` has been wrong for a while. Fix it in the next small PR.
- The cabin's coffee situation is a serious issue and has been referred to facilities.
- Ines asked whether we could stop calling the export module "the easy one." It was not agreed.

## Action items

- **Dana:** Raise the optional-dependency question on the design call.
- **Mateus:** Draft the tax edge-case list and share it in the team channel.
- **Kofi:** Count the timezone-sensitive call sites in `dates`.
- **Priya:** Fix the `discounts` README example and open the PR.
- **Ines:** Keep the PDF renderer prototype outside the core repo for now.

## Closing

Dana closed by saying the offsite was useful mainly because it got the tax question out of the way. Next offsite is tentatively in the summer, and the group agreed to hold it somewhere with better coffee.
