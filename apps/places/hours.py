"""Reads OpenStreetMap opening hours well enough to warn about a visit planned while closed.

The full opening_hours syntax is large (holidays, months, week numbers, sunrise...). This reads the
weekly part that covers nearly all shops, cafés and museums, such as "Mo-Fr 09:00-17:00; Sa
10:00-14:00; Su off", "24/7" and times past midnight like "18:00-02:00". Anything it can't be sure
about makes the whole answer "unknown", so the app stays silent rather than warn wrongly.
Public-holiday rules ("PH off") are left out, because the app doesn't know local holidays.
"""

import re
from dataclasses import dataclass

DAYS = ("mo", "tu", "we", "th", "fr", "sa", "su")
DAY_MINUTES = 24 * 60

OPEN = "open"
CLOSED = "closed"
CLOSES_EARLY = "closes_early"
UNKNOWN = "unknown"

TIME_RANGE = re.compile(r"^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$")
# Months, dates, weeks, holidays other than PH, and sun times: beyond this reader.
UNSUPPORTED = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|week|sh|easter|sunrise|sunset|dawn|"
    r"dusk)\b|\d{4}|\[|\+|\"",
    re.IGNORECASE,
)


class Unreadable(Exception):
    pass


@dataclass(frozen=True)
class Week:
    """Opening times per weekday (Monday is 0), in minutes from that day's midnight. An end past
    1440 runs into the next day."""

    days: tuple


def _minutes(hours, minutes):
    value = int(hours) * 60 + int(minutes)
    if int(minutes) > 59 or value > 48 * 60:
        raise Unreadable
    return value


def _times(text):
    if text in ("off", "closed"):
        return ()
    ranges = []
    for part in text.split(","):
        match = TIME_RANGE.match(part.strip())
        if not match:
            raise Unreadable
        start = _minutes(match.group(1), match.group(2))
        end = _minutes(match.group(3), match.group(4))
        if end <= start:
            end += DAY_MINUTES  # past midnight
        ranges.append((start, end))
    return tuple(ranges)


def _days(text):
    chosen = set()
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            first, last = (piece.strip() for piece in part.split("-", 1))
            if first not in DAYS or last not in DAYS:
                raise Unreadable
            index = DAYS.index(first)
            while True:
                chosen.add(index)
                if DAYS[index] == last:
                    break
                index = (index + 1) % 7
        elif part in DAYS:
            chosen.add(DAYS.index(part))
        else:
            raise Unreadable
    return chosen


def parse(text):
    """The weekly schedule in an opening_hours value, or None when it can't be read safely."""
    text = " ".join((text or "").lower().split())
    if not text or UNSUPPORTED.search(text):
        return None
    if text == "24/7":
        return Week(days=tuple(((0, DAY_MINUTES),) for _ in DAYS))
    week = [None] * 7
    try:
        for rule in filter(None, (rule.strip() for rule in re.split(r";|\|\|", text))):
            if rule.startswith("ph"):
                continue
            match = re.match(r"^([a-z]{2}(?:\s*[,-]\s*[a-z]{2})*)?\s*(.*)$", rule)
            day_part, time_part = match.group(1), match.group(2).strip()
            if day_part and "ph" in day_part:
                # "Sa,PH 10:00-14:00": the weekday part still holds.
                day_part = ",".join(d for d in re.split(r"\s*,\s*", day_part) if d != "ph")
            if not time_part:
                raise Unreadable
            times = _times(time_part)
            # Later rules replace earlier ones for the days they name, as in OpenStreetMap.
            for day in _days(day_part) if day_part else range(7):
                week[day] = times
    except Unreadable, AttributeError:
        return None
    if all(day is None for day in week):
        return None
    # Days no rule mentions are closed.
    return Week(days=tuple(day or () for day in week))


def check(text, date, start, end):
    """Whether a visit on `date` from `start` to `end` (times) fits the opening hours."""
    week = parse(text)
    if week is None:
        return UNKNOWN
    begin = start.hour * 60 + start.minute
    finish = end.hour * 60 + end.minute
    if finish <= begin:
        finish += DAY_MINUTES
    weekday = date.weekday()
    ranges = list(week.days[weekday])
    # Opening that started the day before and runs past midnight.
    ranges += [(s - DAY_MINUTES, e - DAY_MINUTES) for s, e in week.days[(weekday - 1) % 7]]
    for range_start, range_end in ranges:
        if range_start <= begin < range_end:
            return OPEN if finish <= range_end else CLOSES_EARLY
    return CLOSED


def closing_time(text, date, start):
    """When the place closes, for a visit that starts while it's open. None when unknown."""
    week = parse(text)
    if week is None:
        return None
    begin = start.hour * 60 + start.minute
    weekday = date.weekday()
    ranges = list(week.days[weekday])
    ranges += [(s - DAY_MINUTES, e - DAY_MINUTES) for s, e in week.days[(weekday - 1) % 7]]
    for range_start, range_end in ranges:
        if range_start <= begin < range_end:
            minutes = range_end % DAY_MINUTES
            return f"{minutes // 60:02d}:{minutes % 60:02d}"
    return None
