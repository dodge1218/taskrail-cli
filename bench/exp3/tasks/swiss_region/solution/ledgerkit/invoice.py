from decimal import ROUND_HALF_UP, Decimal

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

    def _raw_total(self):
        return self.subtotal() - self.discount() + self.tax()

    def total(self):
        raw = self._raw_total()
        if self.region == "CH":
            return (raw / Decimal("0.05")).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * Decimal("0.05")
        return raw

    def rounding_adjustment(self):
        return self.total() - self._raw_total()
