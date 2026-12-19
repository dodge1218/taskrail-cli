import money


def total_line(items):
    return "Total: " + money.format_money(sum(items))
