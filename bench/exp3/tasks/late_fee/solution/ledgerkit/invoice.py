from decimal import Decimal

from . import discounts, money, tax


class Invoice:
    def __init__(self, lines, region="US-CA", discount_pct="0"):
        self.lines = [dict(l) for l in lines]
        self.region = region
        self.discount_pct = money.D(discount_pct)

    def line_total(self, line):
        return money.quantize(money.D(line["qty"]) * money.D(line["unit"]))

    def subtotal(self):
        return sum((self.line_total(l) for l in self.lines), Decimal("0"))

    def discount(self):
        return discounts.amount(self.subtotal(), self.discount_pct)

    def tax(self):
        base = self.subtotal() - self.discount() if tax.is_eu(self.region) else self.subtotal()
        return tax.tax_for(self.region, base)

    def total(self):
        return self.subtotal() - self.discount() + self.tax()

    def late_fee(self, days_late):
        total = self.total()
        fee = total * Decimal("0.015") * Decimal(days_late) / Decimal(30)
        return money.quantize(min(fee, total * Decimal("0.10")))
