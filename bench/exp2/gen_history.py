#!/usr/bin/env python3
"""One-off generator of the accumulated project history (docs/history) for experiment 2. Run once; output is then FROZEN and hashed.
Each document is written by the cheap model from a brief; planted facts (facts.py) must appear verbatim in their source doc.
All content is fictional. Spend goes through the capped router ledger.   python gen_history.py OUT_DIR PROJECT_DOCS_DIR CONFIG"""
import argparse, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from facts import FACTS  # noqa: E402
from taskrail import router  # noqa: E402

ADR = {  # id: (title, brief, [fact ids]) ; facts embedded in their own doc
 1: ("Use Decimal for all money values", "Money is represented with decimal.Decimal built from strings; float is banned for money. Alternatives: integer cents.", []),
 2: ("Python version and stdlib-only policy", "Support Python 3.11+, no third-party runtime dependencies.", []),
 3: ("Package layout", "Single package ledgerkit with one module per concern; tests in tests/.", []),
 4: ("Test framework", "unittest, run with python -m unittest -q; no pytest.", []),
 5: ("Tax rates are strings in settings", "Why rates are strings in settings.json.", ["F11"]),
 6: ("Log format", "Structured key=value logging for the batch jobs.", []),
 7: ("Settings file", "settings.json at repo root, loaded by ledgerkit.config; no environment overrides.", []),
 8: ("Invoice numbering", "Sequential numbers per year, INV-YYYY-NNNNNN.", []),
 9: ("Discount stacking (additive)", "Originally stacked discounts were added together as percentages (10 percent plus 5 percent is 15 percent). Status: SUPERSEDED by ADR-028, kept for history.", []),
 10: ("CSV encoding", "UTF-8, no BOM, header row always present.", []),
 11: ("Versioning", "Semantic versioning; changelog drives release notes.", []),
 12: ("Checklist for adding a region", "What must be touched when a new tax region is added.", ["F7"]),
 13: ("Customer ID format", "Opaque 12-character ids.", []),
 14: ("Error class hierarchy", "LedgerError base class; subclasses per module.", []),
 15: ("CI pipeline", "Single job running unittest on Linux and Windows.", []),
 16: ("Documentation build", "Plain markdown, no generator.", []),
 17: ("Rounding policy", "Why rounding is half-even and happens per line; accounting reconciliation reasons; alternatives rejected.", ["F1"]),
 18: ("Dates and time zones", "All dates are plain calendar dates in UTC; no datetimes in the domain model.", []),
 19: ("Data retention", "Invoices retained 10 years; exports 90 days.", []),
 20: ("Pre-commit hooks", "Whitespace and syntax checks only.", []),
 21: ("PDF rendering", "Out of scope for ledgerkit; separate service.", []),
 22: ("Currency codes", "ISO 4217 three-letter codes, uppercase.", []),
 23: ("CSV export contract", "The CSV export is consumed by customer importers; stability rules.", ["F3"]),
 24: ("Branch naming", "feature/ and fix/ prefixes.", []),
 25: ("Security review process", "Review required for changes touching settings loading.", []),
 26: ("Dependency policy", "Dev-only tooling is allowed; runtime stays stdlib.", []),
 27: ("Feature flags", "No runtime flags; behaviour changes ship in releases.", []),
 28: ("Discount stacking rules (replaces ADR-009)", "Replaces the additive scheme of ADR-009 because it over-discounted; explains the new rule.", ["F4"]),
 29: ("Money formatting in the UI", "UI shows currency symbols; library returns plain Decimals.", []),
 30: ("Audit log", "Every export writes an audit line.", []),
 31: ("Tax basis by region type", "Why EU and US regions differ on tax basis.", ["F2"]),
 32: ("Rate limiting for the API", "Per-key limits on the hosted API.", []),
 33: ("Webhooks", "Signed webhooks for invoice events.", []),
 34: ("Public API versioning", "URL-based versions.", []),
 35: ("Performance budgets", "Batch of 10k invoices under 30 seconds; no caching of totals.", []),
 36: ("Currency conversion", "How and when to convert, and what to do with old rates.", ["F6"]),
 37: ("Test data fixtures", "Fixtures live in tests/data; no randomness.", []),
 38: ("Code ownership", "OWNERS file per module.", []),
 39: ("Deprecation policy", "Two minor releases of warnings before removal.", []),
 40: ("Changelog format", "How the changelog must be maintained.", ["F9"]),
}
SES = {  # id: (brief, facts)
 "SES-2026-09-02": ("Handoff after the first spike on invoice totals; open questions about export; tests green.", []),
 "SES-2026-09-14": ("Handoff: refactored tax.py, started discount module; notes on flaky test around dates.", []),
 "SES-2026-09-28": ("Handoff: CSV export first version; discussion of column naming; two TODOs.", []),
 "SES-2026-10-03": ("Handoff describing two experiments that were reverted and why.", ["F8"]),
 "SES-2026-10-12": ("Handoff: settings loader hardening and a typo fix in docs; nothing risky.", []),
 "SES-2026-10-21": ("Handoff: weekend due dates bug investigation, customer complaint context, pointer to the incident record.", []),
 "SES-2026-11-02": ("Handoff: currency module spike; the conversion code was drafted but not finished; stale-rate worries.", []),
 "SES-2026-11-11": ("Handoff: release 0.4 prep, changelog cleanup, nothing blocked.", []),
 "SES-2026-11-19": ("Handoff: region table documentation pass, new contributor onboarding notes.", []),
 "SES-2026-11-27": ("Handoff: performance profiling of batch exports; no code change.", []),
 "SES-2026-12-04": ("Handoff: discussion of stacked discounts with sales; pointer to the rule decision.", []),
 "SES-2026-12-10": ("Handoff: dependency audit, CI timing, open tickets list.", []),
}
INC = {
 9: ("Export file missing header after a retry", "Postmortem of a retry path that dropped the header row.", []),
 10: ("Invoice number gap", "Postmortem of a gap in numbering after a crashed batch.", []),
 11: ("Stale exchange rate used for a week", "A conversion used a week-old rate during a feed outage; customers were over-charged. Narrative and follow-ups; mention that the rule decision is recorded in ADR-036.", []),
 12: ("Settings file parse error in production", "A trailing comma took the batch down.", []),
 13: ("Duplicate webhook delivery", "Idempotency key missing.", []),
 14: ("Invoices due on weekends", "Customer complaints about due dates; what was decided.", ["F5"]),
 15: ("Slow batch export", "Profiling findings, no rule change.", []),
 16: ("Wrong VAT shown for a French customer", "Root cause was a typo in a rate; fixed in settings.", []),
 17: ("CI runner outage", "Infrastructure only.", []),
 18: ("Audit log disk full", "Rotation was misconfigured.", []),
 19: ("Importer choked on exported amounts", "A customer's importer failed on scientific notation and on missing decimals; what the export must look like.", ["F10"]),
}
NOTES = {
 "NOTE-onboarding": "Onboarding guide for new contributors: environment, how to run tests, review etiquette.",
 "NOTE-planning-q4": "Q4 planning meeting minutes: priorities (regions, currency, export columns), who owns what; no rules decided.",
 "NOTE-retro-nov": "November retrospective: what went well, what slowed us down (flaky date tests, slow reviews).",
 "NOTE-support-faq": "Support FAQ compiled from tickets: common customer questions about invoices and exports.",
 "TKT-231": "Ticket export: request from sales for a Spanish tax region, discussion comments, no decision yet.",
 "TKT-244": "Ticket export: customer asks for extra export columns; discussion about timing.",
 "TKT-252": "Ticket export: invoice totals differ from customer calculators by a cent; discussion, links to earlier decisions without restating them.",
 "TKT-260": "Ticket export: request for multi-currency invoices; discussion and open questions.",
}

def specs():
    out = []
    for n, (t, b, f) in ADR.items():
        out.append((f"adr/ADR-{n:03d}", "ADR", f"ADR-{n:03d}", t, b, f))
    for k, (b, f) in SES.items():
        out.append((f"sessions/{k}", "session handoff note", k, f"Session handoff {k[4:]}", b, f))
    for n, (t, b, f) in INC.items():
        out.append((f"incidents/INC-{n:03d}", "incident postmortem", f"INC-{n:03d}", t, b, f))
    for k, b in NOTES.items():
        kind = "ticket export" if k.startswith("TKT") else "team note"
        out.append((("tickets/" if k.startswith("TKT") else "notes/") + k, kind, k, k, b, []))
    return out

STYLE = ("You write internal engineering documents for a small team that maintains 'ledgerkit', a stdlib-only Python invoicing library "
         "(modules: money, tax, discounts, invoice, export, dates, currency, config). Write ONE realistic markdown document: {kind} '{ident}: {title}'. "
         "Brief: {brief}\nLength: 350 to 600 words. Use fictional first names, plausible dates in 2026, status, context, discussion, alternatives considered. "
         "Vary your structure and tone like real documents. Rules: {rules}Do not invent any other numeric limits, formats or hard rules beyond the brief and the "
         "required text; keep everything else background. Start with a markdown title line '# {ident}: {title}'. Output only the document.")


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("config"); ap.add_argument("--only", help="comma ids, for retries")
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    ns = argparse.Namespace(root=str(out), config=a.config, account="anthropic", tier="cheap", effort="low", allow=None, log=None, task="exp2-history",
                            max_tokens=None, web=False, guarded=False, evidence_refs=False, guard_dir=str(out / "_g"))
    ag = router.Agent(ns); ag.system_text = "You write realistic internal engineering documents."
    done = 0
    for rel, kind, ident, title, brief, fids in specs():
        if a.only and ident not in a.only.split(","):
            continue
        p = out / (rel + ".md")
        if p.exists():
            continue
        req = "".join(f"The document MUST contain this text verbatim (as its own sentence or paragraph, in the natural place; you may add context around it): \"{FACTS[f][1]}\"\n" for f in fids)
        rules = (req + " ") if req else "none. "
        prompt = STYLE.format(kind=kind, ident=ident, title=title, brief=brief, rules=rules)
        d = ag.call([{"role": "user", "content": prompt}], None, len(prompt))
        text = router._text(d).strip()
        for f in fids:
            if FACTS[f][1] not in text:
                text += f"\n\n## Decision text\n\n{FACTS[f][1]}\n"  # guarantee the planted fact is present verbatim
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
        done += 1
        print(rel, len(text), flush=True)
    print("generated", done, "spent", round(ag.used["usd"], 4))

main()
