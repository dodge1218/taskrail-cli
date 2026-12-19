import calendar

from . import money


def prorated_amount(monthly_price, start_date, issue_date):
    dim = calendar.monthrange(issue_date.year, issue_date.month)[1]
    used = dim - start_date.day + 1
    return money.quantize(money.D(monthly_price) * money.D(used) / money.D(dim))
