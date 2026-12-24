"""Parse bank transaction exports (CSV) into Transaction records."""
import csv, re
from dataclasses import dataclass
from datetime import date

_AMT = re.compile(r"^(-?)(\$?)(-?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?$")


@dataclass
class Transaction:
    day: date
    description: str
    category: str
    amount: float


def parse_amount(text):
    s = text.strip()
    neg = False
    if s.startswith("(") and s.endswith(")"):
        s, neg = s[1:-1].strip(), True
    m = _AMT.match(s)
    if not m or (m.group(1) and m.group(3)) or ((m.group(1) or m.group(3)) and neg):
        raise ValueError(f"bad amount: {text!r}")
    v = float(m.group(4).replace(",", "") + (m.group(5) or ""))
    return -v if (neg or m.group(1) or m.group(3)) else v


def parse_row(row):
    y, m, d = (int(x) for x in row["date"].split("-"))
    return Transaction(date(y, m, d), row["description"].strip(), row["category"].strip() or "uncategorized", parse_amount(row["amount"]))


def load(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return [parse_row(r) for r in csv.DictReader(fh)]


def load_with_rejects(path):
    out, rej = [], 0
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            try:
                out.append(parse_row(r))
            except ValueError:
                rej += 1
    return out, rej
