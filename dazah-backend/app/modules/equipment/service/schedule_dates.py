from calendar import monthrange
from datetime import date


def add_months(start: date, months: int) -> date:
    """Advance by calendar months, clamping to the last valid day."""
    years, month_index = divmod(start.month - 1 + months, 12)
    year = start.year + years
    month = month_index + 1
    return date(year, month, min(start.day, monthrange(year, month)[1]))
