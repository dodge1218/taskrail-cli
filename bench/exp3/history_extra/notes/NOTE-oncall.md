# NOTE-oncall: On-call Rotation and Escalation Guide

**Date:** 2026-02-17
**Authors:** Priya Nandakumar, with input from Tomasz Lindqvist and Ade Okonkwo
**Status:** Draft for team review

## Why we're writing this

We've had three incidents in the last quarter where the person on call didn't know who owned the module that was failing, so the page sat for a while. This note sets out who is on call, what the role covers, and how to escalate. Some of it is still open, and we've marked those parts.

## Rotation

Ledgerkit is small, so the rotation is weekly and runs Monday to Monday. Tomasz is building a shared calendar, and until that exists the schedule lives in the pinned message in #ledgerkit-dev. Swaps are fine. Post the swap in the channel so nobody is surprised.

## What the on-call person owns

The on-call person triages anything that comes in through the issue tracker's `urgent` label or a bug report from a downstream integrator. You are not expected to fix everything yourself. Your job is to:

- Reproduce the problem, or confirm that you can't.
- Identify which module is involved. Most reports touch one of `money`, `tax`, `discounts`, `invoice`, `export`, `dates`, `currency`, or `config`.
- Decide whether it is a rounding or money-correctness problem, which always gets escalated, or something lower-risk that can wait for normal triage.

## Module owners

Ade owns `money`, `currency`, and `tax`. Tomasz owns `invoice` and `discounts`. Priya owns `export`, `dates`, and `config`. Ownership is a routing aid, not a gag order. Anyone on the team can touch any module, but the owner gets the first look.

## Escalation

The escalation path is:

1. On-call triages and posts an initial note in #ledgerkit-dev, including the module, the reproduction steps, and whether you think it's a correctness issue.
2. If it affects computed totals (anything in `money`, `tax`, or `discounts` that changes an amount), ping the module owner directly and tag Priya.
3. If the owner doesn't reply, ping Priya. She is the backup for everything.
4. If the issue is reported as a potential data problem in exported files, Ade joins immediately, regardless of who is on call.

Nobody has agreed on how long to wait before escalating. Ade thinks "wait a bit, then ping" is too vague and wants a hard figure. Priya prefers judgement and doesn't want us to invent a number we can't back up. We'll decide at the next sync, so for now use your judgement and say in the channel what you're waiting on.

## Things that tripped us up

- The `config` module loads defaults from environment variables. Two incidents came down to a stale local override, so check your environment before assuming a bug in the code.
- `export` output looks correct in review but fails on downstream parsers. Always ask the reporter which parser they use.
- Currency rounding changes look harmless in a diff. Treat them as money changes.

## Open questions

- Do we want a separate on-call for the docs site?
- Should we add a changelog entry template for hotfixes?
- Tomasz suggests a short postmortem for every `urgent` close. Nobody has objected yet, but nobody has volunteered to write the template either.

Please add comments inline. We'll go over this at Thursday's sync.
