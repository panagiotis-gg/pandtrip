"""The trip as a calendar (iCalendar, RFC 5545) that phones subscribe to and read again every so
often, so the calendar follows the plan.

Times are "floating": 10:00 means 10:00 wherever the phone is, which is how the plan is written,
in the local time of each city.
"""

from datetime import datetime, timedelta

from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from . import itinerary, selectors
from .models import ItineraryItem

# Stops get a reminder this long before; flights and trains when it's time to leave.
REMIND_MINUTES = 15


def _escape(text):
    return (
        str(text)
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold(line):
    """Lines longer than 75 bytes go on, each next part after a space, never splitting a letter."""
    out, current = [], ""
    for char in line:
        if len((current + char).encode()) > (75 if not out else 74):
            out.append(current)
            current = ""
        current += char
    out.append(current)
    return "\r\n ".join(out)


def _date(value):
    return value.strftime("%Y%m%d")


def _moment(day, value):
    return datetime.combine(day, value).strftime("%Y%m%dT%H%M%S")


def _event(uid, stamp, lines):
    return ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}", *lines, "END:VEVENT"]


def _alarm(minutes, text):
    return [
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{_escape(text)}",
        f"TRIGGER:-PT{minutes}M",
        "END:VALARM",
    ]


def _item_lines(item, base_url):
    ends_day = item.date + timedelta(days=1) if item.arrives_next_day else item.date
    ends_at = item.ends_at if (ends_day, item.ends_at) > (item.date, item.starts_at) else None
    lines = [
        f"SUMMARY:{_escape(item.display_name)}",
        f"DTSTART:{_moment(item.date, item.starts_at)}",
        f"DTEND:{_moment(ends_day, ends_at)}" if ends_at else "DURATION:PT15M",
    ]
    description, alarm = [], []
    if item.is_transport:
        lines.append(f"LOCATION:{_escape(item.origin)}")
        if item.access_minutes:
            description.append(_("Leave at %(time)s") % {"time": item.leave_at.strftime("%H:%M")})
        description.append(_("Be there by %(time)s") % {"time": item.at_terminal.strftime("%H:%M")})
        remind = item.buffer + (item.access_minutes or 0)
        alarm = _alarm(remind, _("Time to leave for %(name)s") % {"name": item.display_name})
    else:
        if item.place is not None:
            where = ", ".join(filter(None, (item.place.address, item.place.locality)))
            lines.append(f"LOCATION:{_escape(where or item.place.display_name)}")
            if item.place.lat is not None:
                lines.append(f"GEO:{item.place.lat:.6f};{item.place.lon:.6f}")
        alarm = _alarm(REMIND_MINUTES, item.display_name)
    if item.note:
        description.append(item.note)
    day_url = base_url + reverse("trips:day", args=[item.trip_id, item.date.isoformat()])
    description.append(day_url)
    lines.append(f"DESCRIPTION:{_escape(chr(10).join(description))}")
    lines.append(f"URL:{day_url}")
    if item.status == ItineraryItem.Status.DONE:
        lines.append("STATUS:CONFIRMED")
    # Reminders come after the event's own fields, as the standard asks.
    return lines + alarm


def build(member, base_url):
    """The calendar text for one person's link to one trip, in their language."""
    trip = member.trip
    with translation.override(member.user.locale):
        stamp = timezone.now().strftime("%Y%m%dT%H%M%SZ")
        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Pandtrip//Trip plan//EN",
            "CALSCALE:GREGORIAN",
            "METHOD:PUBLISH",
            f"X-WR-CALNAME:{_escape(trip.name)}",
            "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
            "X-PUBLISHED-TTL:PT1H",
        ]
        for stop in selectors.stops_of(trip):
            lines += _event(
                f"city-{stop.pk}@pandtrip",
                stamp,
                [
                    f"SUMMARY:{_escape(stop.city.display_name)} · {_escape(trip.name)}",
                    f"DTSTART;VALUE=DATE:{_date(stop.starts_on)}",
                    f"DTEND;VALUE=DATE:{_date(stop.ends_on + timedelta(days=1))}",
                    "TRANSP:TRANSPARENT",
                    *([f"LOCATION:{_escape(stop.stay_name)}"] if stop.stay_name else []),
                ],
            )
        days = itinerary.trip_days(trip)
        items = trip.items.exclude(status=ItineraryItem.Status.SKIPPED).select_related("place")
        for item in items:
            if item.date in days:
                lines += _event(f"item-{item.pk}@pandtrip", stamp, _item_lines(item, base_url))
        lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)
