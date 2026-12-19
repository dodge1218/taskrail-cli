# NOTE-hiring: Platform team hiring plan (working notes)

**Date:** 2026-03-12
**Attendees:** Priya, Dmitri, Hana, Tomasz (notes)
**Context:** Follow-up to the Q1 capacity review. Nothing here is approved yet; Priya takes the headcount request to leadership next week.

## Why we're talking about this

The platform team currently owns `money`, `tax`, `discounts`, `invoice`, `export`, `dates`, `currency`, and `config`. Dmitri pointed out that most of the open issues in the tracker touch at least two of these modules, which means reviews take longer than they should and only two of us really understand the `invoice` → `export` path end to end. That's the main argument for adding someone, and probably a second person later.

Hana was less convinced it's a headcount problem. Her view is that roughly a third of the backlog is cleanup we could do ourselves if we stopped picking up feature requests from sales every other week. She'd like us to commit to that before asking for anyone.

## Discussion

**What the role looks like.** Everyone agreed the first hire should be comfortable with pure Python and the standard library, since we don't take third-party dependencies and that's not negotiable for this package. Tomasz asked whether we need someone with accounting background. Dmitri said domain knowledge helps but can be learned; what we can't teach quickly is writing careful, well-tested code around rounding and dates. We'll weight the interview toward that.

**Where they'd start.** Probably `export` and `dates`. They're self-contained enough to learn the codebase without touching the tax rules, and the open bug about timezone-naive timestamps in CSV output would be a good first ticket. Hana would rather they not start in `config` because the defaults there leak into everything.

**Interview loop.** Tomasz drafted a take-home that asks for a small function in `discounts` plus tests. Hana thinks it's too long. Nobody disagreed with keeping it to one exercise. We didn't settle on the time box; Tomasz will propose something and circulate it.

**Contractors vs. full-time.** Brief discussion. Priya noted that a contractor could cover the cleanup backlog for a quarter while we run the full search. Dmitri is wary of onboarding overhead for someone who'd leave. No decision.

## Open questions

- Do we want to ask for one hire or two? Priya thinks one is more defensible this cycle.
- Should the on-call rotation for the invoicing path include the new hire in their first month? Hana says no, Dmitri says it depends on whether the rotation is still just the three of us.
- Who owns the decision about dropping the `currency` module's legacy lookup table? It came up again and nobody wanted to claim it.

## Action items

- **Priya**: draft the headcount request (one role, with the case for it) and send to leadership by Thursday.
- **Hana**: list backlog items she considers self-serve cleanup, tagged by module.
- **Tomasz**: circulate the revised take-home draft for comments.
- **Dmitri**: write a short onboarding path for `export` and `dates` so we can judge how long ramp-up takes in practice.

## Next steps

We'll revisit once Priya hears back from leadership. If the answer is no, Hana's cleanup list becomes the Q2 plan regardless.
