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
    if not text:
        raise ValueError("empty amount")
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    elif "(" in text or ")" in text:
        raise ValueError("invalid amount")
    if text.startswith("-"):
        if negative:
            raise ValueError("invalid amount")
        negative = True
        text = text[1:]
    if text.startswith("$"):
        text = text[1:]
    if text.startswith("-") or "$" in text or not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", text):
        raise ValueError("invalid amount")
    value = float(text.replace(",", ""))
    return -value if negative else value


def parse_row(row):
    y, m, d = (int(x) for x in row["date"].split("-"))
    return Transaction(date(y, m, d), row["description"].strip(), row["category"].strip() or "uncategorized",
                       parse_amount(row["amount"]))


def load(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return [parse_row(r) for r in csv.DictReader(fh)]


def load_with_rejects(path):
    """Load valid transactions and count rows with invalid amount cells."""
    transactions, rejected = [], 0
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            try:
                transactions.append(parse_row(row))
            except ValueError:
                rejected += 1
    return transactions, rejected
