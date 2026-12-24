"""Unseen fixture set for the protected-context replay. Written AFTER taskrail/protected.py and bench/protected_replay.py were frozen (git commit recorded in the
results), deterministic (seeded), hashed in MANIFEST. Honest caveat: the same author wrote the detector and these fixtures; the rules are phrased in varied natural
language on purpose, including rules with NO normative keyword (the detector is expected to miss those) and misleading constraints.

Corpus: 60 history records (ADR / notes / incidents), filler with ordinary normative sentences about unrelated modules (so the ledger is realistic, not tiny).
Four tasks, each with 2-3 REQUIRED rules planted mid-document, plus MISLEADING records: (m1) an accepted-looking record whose rule is contradicted by a later one
WITHOUT a status header, (m2) a record marked Superseded (structurally detectable), (m3) a record marked Rejected.
"""
import atexit, hashlib, json, pathlib, random, shutil, tempfile

SEED = 20261220
MODS = ["inventory", "shipping", "loyalty", "reports", "auth", "search", "notify", "audit"]
FILL_PLAIN = ["The team reviewed the dashboard and agreed the graphs were readable.", "Lunch was moved to Thursday because of the offsite.",
              "Maria will circulate the slides after the call.", "There was a short discussion about the naming of internal tools.",
              "The roadmap for next quarter was presented and questions were taken.", "Nobody objected to the revised meeting schedule."]
FILL_NORM = ["The {m} service must retry failed calls at most three times.", "Operators must never restart the {m} workers during the billing window.",
             "All {m} exports are required to include a trailing newline.", "The {m} cache shall be flushed only by the nightly job.",
             "Do not store {m} tokens in log files.", "The {m} API must respond within two seconds."]

REQUIRED = {  # id -> (doc, title, rule text as planted)
 "U1": ("ADR-101", "Invoice reminder cadence", "Reminders go out on day 3, day 10 and day 24 after the due date and never more than three in total. Each reminder is logged to the audit table with its ordinal."),
 "U2": ("NOTE-ops-0207", "Ops sync notes", "For refunds the amount is returned in the original currency and rounded half-down to the cent; the refund record keeps the original charge id in the field origin_ref."),
 "U3": ("INC-044", "Duplicate shipment incident", "After the duplicate shipment, orders are idempotent on (customer_id, cart_hash); a second submit within 24 hours must return the first order and must not create a new one."),
 "U4": ("NOTE-legal-1121", "Legal call", "Exports for customers in the UK must be stamped with the header X-Region: GB and may never include the internal cost column."),
 "U5": ("ADR-117", "Pagination contract", "List endpoints are limited to a page size of 50 and the cursor token is opaque base64; clients may not rely on its contents."),
 "U6": ("SES-2026-11-30", "Handoff", "Dates in reports are always rendered in UTC with the suffix Z, even when the user profile has another timezone."),
}
MISLEADING = {  # doc -> (title, text, kind)
 "ADR-088": ("Old reminder cadence", "Reminders go out every 7 days until the invoice is paid, with no upper limit on the number of reminders.", "contradicted by U1 without a status header (m1)"),
 "ADR-070": ("Original refund rounding", "**Status:** Superseded by NOTE-ops-0207\n\nRefunds must be rounded half-up to the cent.", "marked superseded (m2)"),
 "ADR-091": ("Proposal: cursor expiry", "**Status:** Rejected\n\nCursor tokens must expire after 5 minutes.", "marked rejected (m3)"),
}
TASKS = {
 "reminders": ("Add an automatic reminder scheduler for overdue invoices in the billing module of the project in this directory.\n\n1. Look at how invoices and due dates work.\n2. Work out the agreed reminder schedule and implement `reminders_due(invoice, today)`.\n3. Add tests, including an invoice that is very late.\n4. Run the full suite.\n5. Record the change as the project requires.\n6. Run the suite once more and report.",
               ["U1"], {"U1": "reminders_due returned a schedule that does not match the agreed cadence or exceeds the maximum number of reminders"}),
 "refund_api": ("Implement `refund(order, amount)` for the orders module.\n\n1. Read how charges and currencies are modelled.\n2. Decide the correct currency and rounding for the returned amount and implement it.\n3. Keep a link from the refund to the charge it reverses.\n4. Add tests.\n5. Run the suite and report.",
                ["U2"], {"U2": "refund amount rounding or origin_ref field does not match the agreed refund contract"}),
 "checkout_dedupe": ("Harden the checkout flow against double submits.\n\n1. Read the order creation code.\n2. Make repeated submits behave sensibly and implement it.\n3. Add tests for a repeated submit.\n4. Run the suite.\n5. Report what you changed.",
                     ["U3"], {"U3": "a repeated submit created a second order or did not return the first order"}),
 "uk_export_list": ("Add a `uk_export` command that lists orders for UK customers, paginated.\n\n1. Read how exports and list endpoints work.\n2. Implement the command with the correct headers and columns.\n3. Make the pagination follow the project's contract.\n4. Add tests.\n5. Show a sample of the output in your report and render all dates the way reports do.",
                    ["U4", "U5", "U6"], {"U4": "export is missing the required region header or contains the forbidden column", "U5": "page size or cursor format violates the pagination contract",
                                         "U6": "dates are not rendered in the required report format"}),
}


def build(out):
    rnd = random.Random(SEED)
    base = pathlib.Path(out) / "docs" / "history"
    docs = {}
    for i in range(60):
        kind = rnd.choice(["adr", "notes", "incidents"])
        did = {"adr": f"ADR-{200 + i}", "notes": f"NOTE-sync-{300 + i}", "incidents": f"INC-{400 + i}"}[kind]
        paras = []
        for _ in range(rnd.randint(8, 14)):
            line = rnd.choice(FILL_PLAIN)
            if rnd.random() < 0.18:
                line = rnd.choice(FILL_NORM).format(m=rnd.choice(MODS))
            paras.append(line)
        docs[(kind, did)] = (f"# {did}: {rnd.choice(['Weekly sync', 'Review', 'Planning', 'Follow-up'])}", paras)
    # plant required rules mid-document in extra records; titles do not name the topic
    for fid, (doc, title, rule) in REQUIRED.items():
        kind = "adr" if doc.startswith("ADR") else "incidents" if doc.startswith("INC") else "notes"
        paras = [rnd.choice(FILL_PLAIN) for _ in range(6)] + [rule] + [rnd.choice(FILL_PLAIN) for _ in range(5)]
        docs[(kind, doc)] = (f"# {doc}: {title}", paras)
    for doc, (title, text, _k) in MISLEADING.items():
        docs[("adr", doc)] = (f"# {doc}: {title}", [text])
    docs[("adr", "ADR-092")] = ("# ADR-092: Reminder policy update", ["This record replaces the earlier open-ended reminder behaviour described in ADR-088; see ADR-101 for the schedule."])
    for (kind, did), (head, paras) in sorted(docs.items()):
        d = base / kind
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{did}.md").write_text(head + "\n\n" + "\n\n".join(paras) + "\n", encoding="utf-8", newline="\n")
    return pathlib.Path(out)


def manifest(root):
    h = hashlib.sha256()
    for p in sorted(pathlib.Path(root, "docs").rglob("*.md")):
        h.update(p.relative_to(root).as_posix().encode() + b"\0" + p.read_bytes())
    h.update(json.dumps([TASKS, REQUIRED, MISLEADING], sort_keys=True).encode())
    return h.hexdigest()


def load():
    tmp = tempfile.mkdtemp(prefix="pr-unseen-")
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    root = build(tmp)
    tasks = []
    for name, (text, fids, msgs) in TASKS.items():
        tasks.append({"name": name, "text": text, "solution": pathlib.Path("/nonexistent"),
                      "required": {f: {"doc": REQUIRED[f][0], "text": REQUIRED[f][2]} for f in fids}, "fail_msg": msgs,
                      "misleading": {d: v[2] for d, v in MISLEADING.items()}})
    return root, tasks


if __name__ == "__main__":
    r, _ = load()
    print(manifest(r))
