# NOTE-design-review-a: Audit log design review

**Date:** 2026-02-17
**Attendees:** Priya Raman, Tomás Okafor, Ellen Brandvold, Joel Mensah (notes)
**Scope:** Proposed audit log for `ledgerkit` invoice lifecycle events

## Background

Finance-side users have asked whether `ledgerkit` can show who changed an invoice and when. Right now the library has no record of mutations. Anything that touches `invoice` state, including line edits, discount application, and status transitions, leaves no trace. The request came in through the export channel, but the need is really about the library itself, so we agreed to design it there.

Constraint going in: stdlib only. No new dependencies, no SQLite-specific assumptions in the core. The audit log should be an interface with a default in-memory and file-backed implementation.

## Discussion

**Where events are emitted.** Tomás wants events emitted from `invoice` methods, not from `export` or `config`. Reasoning: `export` only sees final state, and `config` is not a state-changing module. Priya agreed but asked that `tax` and `discounts` not emit directly. They should return results, and `invoice` decides what to record. Everyone agreed.

**What an event contains.** Ellen raised that the event should capture the before and after value for changed fields, not just a message string. She wants to be able to reconstruct a total at any point in time. Joel noted that `money` values are already immutable, so storing them directly is safe, but serialization needs a decision. We did not settle the exact serialized form. Tomás will draft two options and we will pick one async.

**Ordering and integrity.** Priya proposed that each event reference the hash of the previous event so tampering is detectable. Tomás was skeptical that a hash chain adds much for a library that users can monkeypatch anyway. Ellen's response: the audit log is for users' compliance teams, not for defending against a hostile process. The chain is still worth doing because it catches truncation and accidental reordering. We left the choice of hash in the design doc for now; nobody wanted to pin it in these notes.

**Timestamps.** The `dates` module already has helpers, but Joel pointed out that they assume local time in two places. Agreed that audit events should store timezone-aware UTC. Ellen asked whether the caller can override the clock for testing. Yes, via injection, not a global.

**Failure behavior.** Long discussion here. If the log write fails, should the invoice mutation fail? Tomás argued yes, because an unlogged change is worse than a failed one for audit purposes. Priya thought that is hostile to users who just want invoice math. We compromised: the default is strict, and a documented non-strict mode exists for callers who accept the risk. Ellen wants the non-strict mode to emit a warning through the standard `logging` module, not silently drop.

**Retention and rotation.** Nobody knows what finance actually needs. Action item for Ellen to ask.

## Decisions

1. Events are emitted from `invoice` only. Other modules return values.
2. Events record before and after values for changed fields.
3. Events are chained to the previous event for integrity checks.
4. Timestamps are UTC, clock injectable.
5. Default write-failure behavior is strict; non-strict mode is opt-in and logs a warning.

## Open questions

- Serialized event format (Tomás, two options by next review).
- Retention and rotation requirements (Ellen, ask finance).
- Whether `export` should include audit history by default.

## Action items

- Tomás: draft serialization options and event schema.
- Priya: write the strict and non-strict failure paths in the spike branch.
- Ellen: confirm retention needs with finance contact.
- Joel: audit `dates` helpers for naive datetime use and file issues.

Next review in two weeks.
