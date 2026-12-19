from . import config, money


def rate(cur):
    return money.D(config.load()["rates"][cur]["per_usd"])


def convert(amount_usd, cur):
    return money.D(amount_usd) * rate(cur)
