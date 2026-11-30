from datetime import datetime, timezone


def parse_instant(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def in_window(value, start, end):
    return parse_instant(start) <= parse_instant(value) <= parse_instant(end)
