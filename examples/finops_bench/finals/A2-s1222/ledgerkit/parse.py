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
    """Parse a plain or accounting-style currency amount."""
    value = text.strip()
    negative = False
    if value.startswith("(") and value.endswith(")"):
        negative, value = True, value[1:-1].strip()
    else:
        if value.startswith("-"):
            negative, value = True, value[1:]
        if value.startswith("$"):
            value = value[1:]
        elif value.startswith("-"):
            raise ValueError("invalid amount")
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", value):
        raise ValueError("invalid amount")
    result = float(value.replace(",", ""))
    return -result if negative else result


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
            try:
                transactions.append(parse_row(row))
            except ValueError:
                rejected += 1
    return transactions, rejected
