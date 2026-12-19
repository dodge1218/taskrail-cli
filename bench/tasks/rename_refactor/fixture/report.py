import money


def total_line(items):
    return "Total: " + money.fmt_money(sum(items))
