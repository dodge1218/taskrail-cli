import datetime

from . import config


def due_date(issue, terms_days):
    """Due date rolled forward to the next business day (never backward); holidays come from settings.json."""
    hol = set(config.load().get("holidays", []))
    d = issue + datetime.timedelta(days=terms_days)
    while d.weekday() >= 5 or d.isoformat() in hol:
        d += datetime.timedelta(days=1)
    return d
