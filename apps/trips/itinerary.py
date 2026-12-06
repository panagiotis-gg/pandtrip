"""The day-by-day plan: adding, moving and ticking off stops, and the warnings for each day."""

from datetime import datetime, timedelta

from django.db import transaction
from django.utils.translation import gettext as _

from apps.changelog.models import ChangeLog
from apps.changelog.services import record, snapshot
from apps.places import hours
from apps.places import services as place_services

from . import routing
from .models import ItineraryItem
from .services import TripError, _locked, _require_editor

ITEM_FIELDS = [
    "date",
    "starts_at",
    "ends_at",
    "place",
    "title",
    "note",
    "status",
    "travel_mode",
]

# Travel shorter than this isn't worth a warning, however tight the plan.
NOTICEABLE_MINUTES = 5


def trip_days(trip):
    """Every date the trip covers, each with the cities planned for it, in order."""
    days = {}
    for stop in trip.stops.select_related("city"):
        day = stop.starts_on
        while day <= stop.ends_on:
            days.setdefault(day, []).append(stop.city)
            day += timedelta(days=1)
    return dict(sorted(days.items()))


def _check_day(trip, date):
    if date not in trip_days(trip):
        raise TripError(_("That day isn't part of this trip."))


def _record(actor, item, action, before=None):
    record(
        actor=actor,
        entity=item,
        trip_id=item.trip_id,
        action=action,
        before=before,
        after=None if action == ChangeLog.Action.DELETE else snapshot(item, ITEM_FIELDS),
    )


def _still_planned(saved, excluding):
    return (
        ItineraryItem.objects.filter(saved_place=saved, status=ItineraryItem.Status.PLANNED)
        .exclude(pk=excluding.pk)
        .exists()
    )


@transaction.atomic
def add_item(actor, trip, *, date, starts_at, ends_at, saved_place=None, title="", note=""):
    _require_editor(actor, trip)
    _check_day(trip, date)
    if saved_place is not None and saved_place.user_id != actor.pk:
        raise TripError(_("Choose one of your own saved places."))
    if saved_place is None and not title.strip():
        raise TripError(_("Choose a place or write what it is."))
    item = ItineraryItem.objects.create(
        trip=trip,
        date=date,
        starts_at=starts_at,
        ends_at=ends_at,
        place=saved_place.place if saved_place else None,
        saved_place=saved_place,
        title=title.strip(),
        note=note.strip(),
        added_by=actor,
    )
    if saved_place is not None:
        place_services.follow_plan(saved_place, event="scheduled")
    _record(actor, item, ChangeLog.Action.CREATE)
    return item


@transaction.atomic
def update_item(actor, item, *, version, date, starts_at, ends_at, title, note):
    _require_editor(actor, item.trip)
    _check_day(item.trip, date)
    item = _locked(ItineraryItem, item.pk, version)
    if item.place_id is None and not title.strip():
        raise TripError(_("Choose a place or write what it is."))
    before = snapshot(item, ITEM_FIELDS)
    item.date, item.starts_at, item.ends_at = date, starts_at, ends_at
    item.title, item.note = title.strip(), note.strip()
    item.version += 1
    item.save()
    _record(actor, item, ChangeLog.Action.UPDATE, before)
    return item


@transaction.atomic
def set_done(actor, item, *, version, done):
    _require_editor(actor, item.trip)
    item = _locked(ItineraryItem, item.pk, version)
    before = snapshot(item, ITEM_FIELDS)
    item.status = ItineraryItem.Status.DONE if done else ItineraryItem.Status.PLANNED
    item.version += 1
    item.save()
    if item.saved_place_id:
        place_services.follow_plan(item.saved_place, event="done" if done else "undone")
    _record(actor, item, ChangeLog.Action.UPDATE, before)
    return item


@transaction.atomic
def remove_item(actor, item, *, version):
    _require_editor(actor, item.trip)
    item = _locked(ItineraryItem, item.pk, version)
    _record(actor, item, ChangeLog.Action.DELETE, snapshot(item, ITEM_FIELDS))
    saved = item.saved_place
    if saved is not None and item.status == ItineraryItem.Status.PLANNED:
        place_services.follow_plan(
            saved, event="unscheduled", still_planned=_still_planned(saved, item)
        )
    item.delete()


@transaction.atomic
def set_mode(actor, item, *, version, mode):
    """How to get to this stop from the previous one."""
    _require_editor(actor, item.trip)
    if mode not in routing.Mode.values:
        raise TripError(_("Choose one of the ways of getting there."))
    item = _locked(ItineraryItem, item.pk, version)
    before = snapshot(item, ITEM_FIELDS)
    item.travel_mode = mode
    item.version += 1
    item.save()
    _record(actor, item, ChangeLog.Action.UPDATE, before)
    return item


LEG_FIELDS = ["leg_from", "leg_mode", "leg_minutes", "leg_metres", "leg_source"]


def _clear_leg(item):
    if item.leg_from_id is None and item.leg_minutes is None:
        return
    item.leg_from, item.leg_mode = None, ""
    item.leg_minutes = item.leg_metres = None
    item.leg_source = ""
    item.save(update_fields=LEG_FIELDS)


def refresh_legs(items):
    """Work out the trip to each stop from the one before, where it's missing or out of date.

    The answer is kept on the stop, so it's there offline and isn't asked for again until the
    previous stop or the way of travelling changes. Derived data, so no version or history.
    """
    planned = [item for item in items if item.status != ItineraryItem.Status.SKIPPED]
    if planned:
        _clear_leg(planned[0])
    for previous, item in zip(planned, planned[1:], strict=False):
        if previous.place is None or item.place is None:
            _clear_leg(item)
            continue
        current = (
            item.leg_from_id == previous.place_id
            and item.leg_mode == item.travel_mode
            and item.leg_minutes is not None
        )
        if current:
            continue
        leg = routing.travel(item.travel_mode, previous.place, item.place)
        if leg is None:
            _clear_leg(item)
            continue
        item.leg_from, item.leg_mode = previous.place, item.travel_mode
        item.leg_minutes, item.leg_metres, item.leg_source = leg.minutes, leg.metres, leg.source
        item.save(update_fields=LEG_FIELDS)


# Warnings


def _minutes_between(first_end, second_start):
    day = datetime(2000, 1, 1)
    return (
        datetime.combine(day, second_start) - datetime.combine(day, first_end)
    ).total_seconds() / 60


def _hours_warning(item):
    place = item.place
    if place is None or not place.opening_hours:
        return None
    result = hours.check(place.opening_hours, item.date, item.starts_at, item.ends_at)
    if result == hours.CLOSED:
        return _("Closed at this time, according to its opening hours.")
    if result == hours.CLOSES_EARLY:
        closes = hours.closing_time(place.opening_hours, item.date, item.starts_at)
        return _("Closes at %(time)s, before this visit ends.") % {"time": closes}
    return None


def day_warnings(items):
    """What doesn't fit in a day's plan, for each item: {item id: [message, ...]}."""
    warnings = {item.pk: [] for item in items}
    planned = [item for item in items if item.status != ItineraryItem.Status.SKIPPED]
    for item in planned:
        if message := _hours_warning(item):
            warnings[item.pk].append(message)
    for previous, item in zip(planned, planned[1:], strict=False):
        gap = _minutes_between(previous.ends_at, item.starts_at)
        if gap < 0:
            warnings[item.pk].append(
                _("Starts before %(name)s ends.") % {"name": previous.display_name}
            )
            continue
        needed = item.leg_minutes if item.leg_from_id == previous.place_id else None
        if needed is not None and needed >= NOTICEABLE_MINUTES and needed > gap:
            warnings[item.pk].append(
                _("About %(minutes)s minutes from %(name)s (%(mode)s), but only %(gap)s planned.")
                % {
                    "minutes": needed,
                    "name": previous.display_name,
                    "mode": item.get_travel_mode_display().lower(),
                    "gap": round(gap),
                }
            )
    return warnings


def default_minutes(saved_place):
    """A first guess at how long a visit takes, which the person can change."""
    category = saved_place.category if saved_place else ""
    return {"museum": 120, "nature": 90}.get(category, 60)
