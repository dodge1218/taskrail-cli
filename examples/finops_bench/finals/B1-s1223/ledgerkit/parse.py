"""Parse bank transaction exports (CSV) into Transaction records."""
import csv
import re
from dataclasses import dataclass
from datetime import date

@dataclass
class Transaction:
    day: date
    description: str
    category: str
    amount: float

_AMOUNT = re.compile(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?\Z")
def parse_amount(text):
    """Parse a conventional currency amount."""
    s = text.strip()
    paren = s.startswith("(") and s.endswith(")")
    if paren:
        s = s[1:-1].strip()
    sign = 1
    if s.startswith("-"):
        sign, s = -1, s[1:]
    if s.startswith("$"):
        s = s[1:]
    elif not paren and s.startswith("-$"):
        pass
    if s.startswith("-") or "$" in s or not _AMOUNT.fullmatch(s):
        raise ValueError("invalid amount")
    if paren:
        sign = -1
    return sign * float(s.replace(",", ""))

def parse_row(row):
    y, m, d = (int(x) for x in row["date"].split("-"))
    return Transaction(date(y, m, d), row["description"].strip(), row["category"].strip() or "uncategorized", parse_amount(row["amount"]))

def load(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return [parse_row(r) for r in csv.DictReader(fh)]

def load_with_rejects(path):
    transactions, rejected = [], 0
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            try: transactions.append(parse_row(row))
            except ValueError: rejected += 1
    return transactions, rejected
