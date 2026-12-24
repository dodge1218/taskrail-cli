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

_AMOUNT = re.compile(r"(?P<sign>-)?\$?(?P<value>(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?|\.\d+)")

def parse_amount(text):
    """Parse a signed currency amount, including accounting notation."""
    text = text.strip()
    paren = text.startswith("(") and text.endswith(")")
    if paren:
        text = text[1:-1].strip()
    match = _AMOUNT.fullmatch(text)
    if not match or (paren and match.group("sign")):
        raise ValueError(f"invalid amount: {text!r}")
    value = float(match.group("value").replace(",", ""))
    if paren or match.group("sign"):
        value = -value
    return value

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
            try:
                transactions.append(parse_row(row))
            except ValueError:
                rejected += 1
    return transactions, rejected
