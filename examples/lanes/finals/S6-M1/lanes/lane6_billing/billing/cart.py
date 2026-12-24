"""Shopping cart and checkout. Money is handled in integer cents."""
from decimal import Decimal, ROUND_HALF_UP

PRICES = {"widget": 1999, "gadget": 4550, "gizmo": 125}
COUPONS = {"WELCOME10": 10, "VIP25": 25}  # percent off; each code may be redeemed once per account


class Cart:
    def __init__(self, account, redeemed=None):
        self.account = account
        self.items = {}
        self.coupon = None
        self.redeemed = redeemed if redeemed is not None else set()  # (account, code) pairs already used

    def add(self, sku, qty):
        if sku not in PRICES:
            raise ValueError("unknown sku")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0 or qty > 1000:
            raise ValueError("quantity must be an integer from 1 to 1000")
        new_qty = self.items.get(sku, 0) + qty
        if new_qty > 1000:
            raise ValueError("quantity limit exceeded")
        self.items[sku] = new_qty

    def apply_coupon(self, code):
        if code not in COUPONS:
            raise ValueError("unknown coupon")
        key = (self.account, code)
        if key in self.redeemed:
            raise ValueError("coupon already redeemed")
        self.coupon = code

    def subtotal(self):
        return sum(PRICES[s] * q for s, q in self.items.items())

    def tax(self, rate=Decimal("0.0825")):
        return int((Decimal(self.subtotal()) * rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    def total(self):
        sub = self.subtotal()
        if self.coupon:
            sub -= sub * COUPONS[self.coupon] // 100
        return sub + self.tax()

    def checkout(self):
        total = self.total()
        if self.coupon:
            key = (self.account, self.coupon)
            if key in self.redeemed:
                raise ValueError("coupon already redeemed")
            self.redeemed.add(key)
        return {"account": self.account, "total_cents": total, "items": dict(self.items)}
