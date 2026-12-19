#!/usr/bin/env python3
"""Generate the extra history documents for experiment 3 (run once, then frozen and hashed). Four worker threads; spend goes through the capped router ledger.
python gen_history.py OUT_DIR CONFIG"""
import argparse, concurrent.futures, pathlib, sys
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "exp2")); sys.path.insert(0, str(HERE.parents[1]))
from facts3 import FACTS  # noqa: E402
from taskrail import router  # noqa: E402

T = lambda *a: a
ADR = {41: "Batch job scheduling", 42: "Idempotency keys for exports", 43: "Locale handling in labels", 44: "Plugin hooks for custom fields", 45: "Handling of zero-value invoices",
       46: "Soft deletes for customers", 47: "Retry policy for webhook delivery", 48: "Config validation at startup", 49: "Naming of internal exceptions", 50: "Support for multiple tax IDs",
       51: "Archive format for old invoices", 52: "Test parallelism", 53: "Security headers on the hosted API", 54: "Handling of leap days in reports", 55: "Customer notes field limits",
       56: "Dry-run mode for batch jobs", 57: "Observability metrics list", 58: "Backwards compatibility window", 59: "Release freeze periods", 60: "Package metadata",
       61: "Invoice template variables", 62: "Rate table refresh cadence", 63: "Pagination of list endpoints", 64: "Time budget for the nightly job", 65: "Error codes for the hosted API", 66: "Data export for auditors"}
SES = {"2026-01-14": "Handoff after the onboarding of two contributors; tooling notes", "2026-02-09": "Handoff on the documentation cleanup", "2026-03-03": "Handoff: flaky test hunt", "2026-03-30": "Handoff: dependency bumps",
       "2026-04-21": "Handoff: performance experiments on batch totals", "2026-05-18": "Handoff: audit log work", "2026-06-12": "Handoff: API key rotation", "2026-07-08": "Handoff: planning the Q3 roadmap",
       "2026-08-04": "Handoff: CI migration", "2026-09-22": "Handoff: reviewing open pull requests", "2026-10-27": "Handoff: release 0.4 retrospective follow-ups",
       "2026-11-24": "Handoff after a spike on subscription-style billing and several unrelated chores; the proration rule that was settled during the spike is mentioned in the middle of the notes"}
INC = {20: "Disk alert on the export host", 21: "Refund disputes in November", 22: "Webhook signature mismatch", 23: "Slow report generation", 24: "Expired TLS certificate", 25: "Batch job double-run",
       26: "Wrong locale in invoice labels", 27: "Missing audit lines", 28: "Queue backlog after deploy", 29: "Misrouted support emails", 30: "Stale cache after config edit", 31: "Import tool crash on empty file"}
NOTES = {"NOTE-finance-sync-1103": "Finance sync minutes, 3 November: attendees, month-end close, accruals, a vendor contract renewal, the late-payment policy discussion with its outcome in the middle, and action items",
         "NOTE-partner-call-1118": "Partner onboarding call notes, 18 November: partner's systems, auth, rate limits, test accounts, the payload format agreed for their importer in the middle, timelines",
         "NOTE-escalations-q4": "Customer escalations review for Q4: a list of five customer escalations with owners; the Swiss customer's case and the resulting invoicing decisions are one item in the middle",
         "NOTE-standup-w42": "Standup notes week 42", "NOTE-standup-w47": "Standup notes week 47", "NOTE-roadmap-h1": "Roadmap discussion for the first half of next year",
         "NOTE-hiring": "Hiring plan notes for the platform team", "NOTE-oncall": "On-call rotation and escalation guide", "NOTE-glossary": "Project glossary of billing terms used in tickets",
         "NOTE-design-review-a": "Design review notes for the audit log", "NOTE-design-review-b": "Design review notes for the reporting module", "NOTE-security-review": "Quarterly security review summary",
         "NOTE-retro-sep": "September retrospective", "NOTE-retro-oct": "October retrospective", "NOTE-training": "Training session notes for support staff",
         "NOTE-vendor": "Vendor evaluation of an email delivery provider", "NOTE-budget": "Infrastructure budget review", "NOTE-offsite": "Team offsite summary", "NOTE-qa-plan": "QA plan for the 0.5 release", "NOTE-migration": "Notes on migrating old customer data"}
TKT = {n: t for n, t in zip(range(270, 286), ["Export fails for empty invoice", "Customer asks for PDF numbering", "Typo in settings docs", "Webhook retry question", "Locale of date in export", "Support asks for audit view",
       "Invoice note length", "Duplicate customer records", "Slow nightly job", "API key rotation reminder", "Report totals mismatch in a spreadsheet", "Customer wants quarterly statements",
       "Rename internal module", "Docs build warning", "Request for sandbox environment", "Unclear error message on bad region"])}
FACT_DOC = {v[0]: k for k, v in FACTS.items()}
STYLE = ("You write internal engineering documents for a small team that maintains 'ledgerkit', a stdlib-only Python invoicing library (modules: money, tax, discounts, invoice, export, dates, currency, config). "
         "Write ONE realistic markdown document: {kind} '{ident}': {title}.\nLength: 400 to 650 words. Use fictional first names, plausible 2026 dates, and varied structure and tone like real documents. {rules}"
         "Do not invent any other numeric limits, formats or hard rules beyond what is given; everything else is background, discussion and chatter. Start with a markdown title line. Output only the document.")


def specs():
    out = []
    for n, t in ADR.items(): out.append((f"adr/ADR-{n:03d}", "ADR", f"ADR-{n:03d}", t))
    for k, t in SES.items(): out.append((f"sessions/SES-{k}", "session handoff note", f"SES-{k}", t))
    for n, t in INC.items(): out.append((f"incidents/INC-{n:03d}", "incident postmortem", f"INC-{n:03d}", t))
    for k, t in NOTES.items(): out.append((f"notes/{k}", "team note or meeting minutes", k, t))
    for n, t in TKT.items(): out.append((f"tickets/TKT-{n}", "ticket export with comments", f"TKT-{n}", t))
    return out


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("config"); a = ap.parse_args()
    out = pathlib.Path(a.out)
    ns = argparse.Namespace(root=str(out), config=a.config, account="anthropic", tier="cheap", effort="low", allow=None, log=None, task="exp3-history", max_tokens=None, web=False,
                            guarded=False, evidence_refs=False, guard_dir=str(out / "_g"))
    ag = router.Agent(ns); ag.system_text = "You write realistic internal engineering documents."

    def one(sp):
        rel, kind, ident, title = sp
        p = out / (rel + ".md")
        if p.exists():
            return rel
        fk = FACT_DOC.get(ident)
        rules = ("The document MUST contain this text verbatim, as ordinary discussion in the MIDDLE of the document (never as the title, a heading, or the first or last paragraph; "
                 f"do not emphasise it): \"{FACTS[fk][1]}\"\n" if fk else "")
        prompt = STYLE.format(kind=kind, ident=ident, title=title, rules=rules)
        d = ag.call([{"role": "user", "content": prompt}], None, len(prompt))
        text = router._text(d).strip()
        if fk and FACTS[fk][1] not in text:
            half = len(text) // 2
            cut = text.find("\n\n", half)
            cut = cut if cut > 0 else half
            text = text[:cut] + "\n\n" + FACTS[fk][1] + text[cut:]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
        return rel
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for r in ex.map(one, specs()):
            print(r, flush=True)
    print("spent", round(ag.used["usd"], 4))


main()
