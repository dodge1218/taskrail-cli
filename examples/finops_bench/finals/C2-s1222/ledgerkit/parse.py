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
    number = r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?"
    if text.startswith("(") and text.endswith(")"):
        body = text[1:-1].strip()
        if not re.fullmatch(r"\$?" + number, body):
            raise ValueError("invalid amount")
        return -float(body.replace("$", "").replace(",", ""))
    match = re.fullmatch(r"(-?\$?|\$-?)(" + number + r")", text)
    if not match:
        raise ValueError("invalid amount")
    sign = -1 if "-" in match.group(1) else 1
    return sign * float(match.group(2).replace(",", ""))


def parse_row(row):
    y, m, d = (int(x) for x in row["date"].split("-"))
    return Transaction(date(y, m, d), row["description"].strip(), row["category"].strip() or "uncategorized",
                       parse_amount(row["amount"]))


def load(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return [parse_row(r) for r in csv.DictReader(fh)]


def load_with_rejects(path):
    transactions = []
    rejected_count = 0
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            try:
                transactions.append(parse_row(row))
            except ValueError:
                rejected_count += 1
    return transactions, rejected_count
