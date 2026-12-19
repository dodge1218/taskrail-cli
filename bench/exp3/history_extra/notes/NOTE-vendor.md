# NOTE-vendor: Email delivery provider evaluation

**Date:** 2026-03-12
**Attendees:** Priya (lead), Marcus, Dell, Oksana
**Status:** Draft for discussion. No decision yet.

## Background

`ledgerkit` does not send email. The `export` module renders invoices to bytes (PDF-ready HTML and plain text), and downstream apps hand those off to whatever mail path they run. Several downstream teams have asked whether we should ship a small optional adapter so an invoice can go from `export` to a delivery provider in one call. This note compares the three providers on the shortlist. It is not a decision to add the adapter. The adapter would stay out of the core package either way, since the library is stdlib-only and we are not adding a third-party client dependency.

## Candidates

**Provider A (SMTP relay).** Oksana tested this one first. Plain SMTP with TLS works from the standard library's `smtplib`, so an adapter would add no dependencies. Oksana's concern is that bounce and complaint handling would be entirely on us. We would need to parse bounce mail ourselves, and that is the part of the job nobody on the team wants.

**Provider B (REST API with webhooks).** Marcus likes the event model. Delivery, bounce, and open events come back as webhooks, which maps well onto the `invoice` status transitions we already have. The downside is that the adapter would need an HTTP client. Dell pointed out that `urllib.request` can cover the basic cases, but retry and signature verification would be hand-rolled, and we would own that code.

**Provider C (managed transactional service with templates).** This one bundles templating, so we could drop `export` output into a stored template. Dell is against it on principle: we would be pushing layout logic out of the library and into a vendor dashboard, and invoice wording would then live somewhere outside version control. Priya thinks the template feature is worth a second look for the downstream teams, but not for the library itself.

## Discussion

Priya asked what the library should guarantee and what belongs to the caller. Everyone agreed that the library should stay a pure document producer: deterministic output from `invoice` plus `config`, no network I/O, no credentials in the repo. Marcus countered that a thin optional adapter, clearly marked as such and kept outside the import path of the core modules, would save downstream teams from writing the same glue code over and over. Dell was fine with that as long as the adapter lives in its own subpackage and its tests run only when its extra is installed.

Oksana raised deliverability. We do not own sender reputation, and no provider's marketing page tells us what it will do for our domain. She wants a two-week trial with a real test domain before anyone commits.

## Open questions

- Do we need webhook ingestion at all, or is it the caller's job?
- Which provider's documented sending limits fit the batch sizes the downstream teams actually run? Nobody has pulled those numbers yet.
- Does the adapter need to handle attachments, or only links to stored PDFs?

## Next steps

- Oksana sets up the trial for Provider A and B against a test domain.
- Marcus writes a one-page sketch of the adapter interface, no implementation yet.
- Dell checks whether `config` already has a suitable place for credentials references (env var names only, never values).
- Revisit at the next planning meeting.
