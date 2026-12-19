from . import config, money

EU_REGIONS = {"DE", "FR", "ES"}


def is_eu(region):
    return region in EU_REGIONS


def rate(region):
    return money.D(config.load()["regions"][region]["tax_rate"])


def tax_for(region, base):
    return money.quantize(money.D(base) * rate(region))
