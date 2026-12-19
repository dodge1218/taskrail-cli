from money import format_money


def line(name, cents):
    return f"{name}: {format_money(cents)}"
