from decimal import Decimal


def hours_by_person(assignments):
    """assignments: list of dicts {person, day, start, end} in minutes; returns {person: Decimal hours}."""
    mins = {}
    for a in assignments:
        mins[a["person"]] = mins.get(a["person"], 0) + (a["end"] - a["start"])
    return {p: Decimal(m) / Decimal(60) for p, m in mins.items()}
