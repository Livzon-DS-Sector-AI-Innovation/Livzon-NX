"""Value conversions used by production Bitable record imports."""

from datetime import date, datetime


def extract_sync_text(value: object) -> str | None:
    """Keep the first text or person label used by the record imports."""
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        return str(value.get("name") or value.get("text", "")).strip() or None
    if isinstance(value, list) and value:
        first = value[0]
        if isinstance(first, str):
            return first.strip() or None
        if isinstance(first, dict):
            return str(first.get("name") or first.get("text", "")).strip() or None
    return str(value).strip() or None


def extract_sync_number(value: object) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    text = extract_sync_text(value)
    if text is None:
        return None
    try:
        return float(text)
    except (ValueError, TypeError):
        return None


def parse_sync_date(value: object) -> object:
    """Read ISO dates and local dates from millisecond timestamps."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and 0 < value < 1e15:
        return datetime.fromtimestamp(value / 1000).date()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    # Existing Date values and other legacy inputs pass through unchanged.
    return value
