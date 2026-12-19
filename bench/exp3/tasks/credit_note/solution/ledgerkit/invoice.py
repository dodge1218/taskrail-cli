from decimal import Decimal

from . import config, discounts, money, tax


class Invoice:
    def __init__(self, lines, region="US-CA", discount_pct="0"):
        self.lines = [dict(l) for l in lines]
        self.region = region
        self.discount_pct = money.D(discount_pct)
        self.tax_rate_used = tax.rate(region) if region in config.load()["regions"] else None

    def line_total(self, line):
        return money.quantize(money.D(line["qty"]) * money.D(line["unit"]))

    def subtotal(self):
        return sum((self.line_total(l) for l in self.lines), Decimal("0"))

    def discount(self):
        return discounts.amount(self.subtotal(), self.discount_pct)

    def tax(self):
        base = self.subtotal() - self.discount() if tax.is_eu(self.region) else self.subtotal()
        return money.quantize(money.D(base) * self.tax_rate_used)

    def total(self):
        return self.subtotal() - self.discount() + self.tax()

    def credit_note(self):
        cn = Invoice([{**l, "qty": -money.D(l["qty"])} for l in self.lines], self.region, self.discount_pct)
        cn.tax_rate_used = self.tax_rate_used
        return cn
