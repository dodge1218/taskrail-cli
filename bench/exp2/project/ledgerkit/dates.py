import datetime


def due_date(issue, terms_days):
    """Calendar due date: issue date plus the payment terms."""
    return issue + datetime.timedelta(days=terms_days)
