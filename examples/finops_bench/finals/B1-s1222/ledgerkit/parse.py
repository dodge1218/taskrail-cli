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
    amount: float  # positive = income, negative = expense


def parse_amount(text):
    """Turn an amount cell into a float."""
    text = text.strip()
    pattern = r"(?:\(\s*\$?\s*(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?\s*\)|-\s*\$?\s*(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?|\$?\s*-?\s*(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?)"
    if not re.fullmatch(pattern, text):
        raise ValueError(f"invalid amount: {text!r}")
    negative = text.startswith("(") or text.lstrip().startswith("-") or "-$" in text
    value = float(text.strip("() ").replace("$", "").replace(",", "").replace("-", ""))
    return -value if negative else value


def parse_row(row):
    y, m, d = (int(x) for x in row["date"].split("-"))
    return Transaction(date(y, m, d), row["description"].strip(), row["category"].strip() or "uncategorized",
                       parse_amount(row["amount"]))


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
