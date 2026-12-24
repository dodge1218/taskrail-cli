"""Deterministically generate fixture/data/transactions_2026.csv (seeded; frozen with the workload)."""
import csv, random, sys, pathlib

CATS = ["groceries", "rent", "salary", "utilities", "travel", "dining", "software", "insurance", ""]
DESCS = {"groceries": ["Market Fresh", "Corner Grocer"], "rent": ["Oakview Apartments"], "salary": ["ACME Payroll"],
         "utilities": ["City Power", "Water Dept"], "travel": ["RailCo", "AirLine 7"], "dining": ["Noodle Bar", "Cafe 12"],
         "software": ["CloudIDE Pro", "Notes App"], "insurance": ["SafeHome Mutual"], "": ["Misc"]}


def fmt(amount, rnd):
    """Render an amount in one of the formats real exports use."""
    style = rnd.random()
    a = abs(amount)
    body = f"{a:,.2f}" if a >= 1000 and style < 0.6 else f"{a:.2f}"
    if amount < 0:
        if style < 0.25:
            return f"({body})"
        if style < 0.35:
            return f"-${body}"
        return f"-{body}"
    if style < 0.2:
        return f"${body}"
    if style < 0.3:
        return f" {body} "
    return body


def main(out):
    rnd = random.Random(20261220)
    rows = []
    for i in range(6000):
        m = rnd.randint(1, 12)
        d = rnd.randint(1, 28)
        cat = rnd.choice(CATS)
        if cat == "salary":
            amt = round(rnd.uniform(2500, 4800), 2)
        elif cat == "rent":
            amt = -round(rnd.uniform(1100, 1900), 2)
        else:
            amt = -round(rnd.uniform(3, 1600), 2)
            if rnd.random() < 0.05:
                amt = -amt  # refunds
        rows.append({"date": f"2026-{m:02d}-{d:02d}", "description": rnd.choice(DESCS[cat]), "category": cat, "amount": fmt(amt, rnd)})
    for j, bad in enumerate(["N/A", "", "12..50", "abc", "--5.00", "1,2,3", "TBD"]):
        rows.insert(500 + j * 700, {"date": "2026-06-15", "description": "Import glitch", "category": "dining", "amount": bad})
    p = pathlib.Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["date", "description", "category", "amount"])
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main(sys.argv[1])
