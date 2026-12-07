"""The day-by-day plan: adding, moving and ticking off stops, and the warnings for each day."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import models, transaction
from django.utils.translation import gettext as _

from apps.changelog.models import ChangeLog
from apps.changelog.services import record, snapshot
from apps.core.geo import distance_metres
from apps.core.text import search_key
from apps.places import hours
from apps.places import services as place_services

from . import routing, selectors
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
    "kind",
    "reference",
    "origin",
    "destination",
    "buffer_minutes",
    "access_minutes",
    "exit_minutes",
]
TRANSPORT_FIELDS = (
    "kind",
    "reference",
    "origin",
    "destination",
    "buffer_minutes",
    "access_minutes",
    "exit_minutes",
    "travel_mode",
)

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
    if (
        saved_place is not None
        and saved_place.user_id != actor.pk
        and selectors.shared_place(actor, trip, saved_place.pk) is None
    ):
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


def transport_title(kind, reference, origin, destination):
    """What a flight or train is called in the plan: "Athens → Lisbon · A3 4126"."""
    route = " → ".join(part for part in (origin.strip(), destination.strip()) if part)
    label = ItineraryItem.Kind(kind).label
    return " · ".join(part for part in (route or str(label), reference.strip()) if part)[:200]


def _check_transport(kind):
    if kind not in ItineraryItem.Kind.values or kind == ItineraryItem.Kind.STOP:
        raise TripError(_("Choose a flight, train, ferry or coach."))


@transaction.atomic
def add_transport(actor, trip, *, date, starts_at, ends_at, note="", **fields):
    """A flight, train, ferry or coach on a day of the plan."""
    _require_editor(actor, trip)
    _check_day(trip, date)
    _check_transport(fields["kind"])
    values = {name: fields.get(name) for name in TRANSPORT_FIELDS if name in fields}
    for name in ("reference", "origin", "destination"):
        values[name] = (values.get(name) or "").strip()
    item = ItineraryItem.objects.create(
        trip=trip,
        date=date,
        starts_at=starts_at,
        ends_at=ends_at,
        title=transport_title(
            values["kind"], values["reference"], values["origin"], values["destination"]
        ),
        note=note.strip(),
        added_by=actor,
        **values,
    )
    _record(actor, item, ChangeLog.Action.CREATE)
    return item


@transaction.atomic
def update_transport(actor, item, *, version, date, starts_at, ends_at, note="", **fields):
    _require_editor(actor, item.trip)
    _check_day(item.trip, date)
    _check_transport(fields["kind"])
    item = _locked(ItineraryItem, item.pk, version)
    before = snapshot(item, ITEM_FIELDS)
    for name in TRANSPORT_FIELDS:
        if name in fields:
            value = fields[name]
            setattr(item, name, value.strip() if isinstance(value, str) else value)
    item.title = transport_title(item.kind, item.reference, item.origin, item.destination)
    item.date, item.starts_at, item.ends_at, item.note = date, starts_at, ends_at, note.strip()
    item.version += 1
    item.save()
    _record(actor, item, ChangeLog.Action.UPDATE, before)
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
def skip_item(actor, item, *, version):
    """Plans changed: the stop stays in the day, struck out, and its place goes back on the list
    to visit, unless it's planned on another day too."""
    _require_editor(actor, item.trip)
    item = _locked(ItineraryItem, item.pk, version)
    if item.status != ItineraryItem.Status.PLANNED:
        raise TripError(_("Only a stop still to come can be skipped."))
    before = snapshot(item, ITEM_FIELDS)
    item.status = ItineraryItem.Status.SKIPPED
    item.version += 1
    item.save()
    if item.saved_place_id:
        place_services.follow_plan(
            item.saved_place,
            event="unscheduled",
            still_planned=_still_planned(item.saved_place, item),
        )
    _record(actor, item, ChangeLog.Action.UPDATE, before)
    return item


@transaction.atomic
def restore_item(actor, item, *, version):
    """Undo a skip: the stop is planned again, and so is its place."""
    _require_editor(actor, item.trip)
    item = _locked(ItineraryItem, item.pk, version)
    if item.status != ItineraryItem.Status.SKIPPED:
        raise TripError(_("Only a skipped stop can be put back."))
    before = snapshot(item, ITEM_FIELDS)
    item.status = ItineraryItem.Status.PLANNED
    item.version += 1
    item.save()
    if item.saved_place_id:
        place_services.follow_plan(item.saved_place, event="scheduled")
    _record(actor, item, ChangeLog.Action.UPDATE, before)
    return item


MAX_DELAY_MINUTES = 12 * 60


def _shifted(value, minutes):
    moved = datetime.combine(datetime(2000, 1, 1), value) + timedelta(minutes=minutes)
    return moved.time()


@transaction.atomic
def delay_from(actor, item, *, version, minutes):
    """Running late: move this stop and every later stop that day by the same amount.

    Only the stop tapped is checked against its version. The later ones move from wherever they
    are now, because "everything after this, 30 minutes later" is still right if a companion
    changed one of them meanwhile.
    """
    _require_editor(actor, item.trip)
    if not isinstance(minutes, int) or not 0 < abs(minutes) <= MAX_DELAY_MINUTES:
        raise TripError(_("Choose how much later or earlier."))
    item = _locked(ItineraryItem, item.pk, version)
    later = (
        ItineraryItem.objects.select_for_update()
        .filter(trip_id=item.trip_id, date=item.date, status=ItineraryItem.Status.PLANNED)
        .filter(
            models.Q(starts_at__gt=item.starts_at)
            | models.Q(starts_at=item.starts_at, pk__gt=item.pk)
        )
    )
    moved = [item, *later]
    for stop in moved:
        before = snapshot(stop, ITEM_FIELDS)
        stop.starts_at = _shifted(stop.starts_at, minutes)
        stop.ends_at = _shifted(stop.ends_at, minutes)
        stop.version += 1
        stop.save()
        _record(actor, stop, ChangeLog.Action.UPDATE, before)
    return moved


def free_days(trip, *, excluding):
    """Days of the trip with the fewest stops, for a skipped place to go to instead."""
    days = [day for day in trip_days(trip) if day != excluding]
    counts = {
        row["date"]: row["count"]
        for row in trip.items.filter(status=ItineraryItem.Status.PLANNED)
        .values("date")
        .annotate(count=models.Count("id"))
    }
    return sorted(days, key=lambda day: (counts.get(day, 0), day))[:3]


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
        if item.is_transport:
            # What matters is setting off in time, not the departure itself.
            if _minutes_between(previous.ends_at, item.leave_at) < 0:
                warnings[item.pk].append(
                    _("To make it, leave %(name)s by %(time)s.")
                    % {"name": previous.display_name, "time": item.leave_at.strftime("%H:%M")}
                )
            continue
        if previous.is_transport:
            if previous.arrives_next_day:
                continue
            if _minutes_between(previous.out_at, item.starts_at) < 0:
                warnings[item.pk].append(
                    _("You'll be out of %(name)s around %(time)s.")
                    % {
                        "name": previous.destination or previous.display_name,
                        "time": previous.out_at.strftime("%H:%M"),
                    }
                )
            continue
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


# Suggestions while planning

NEARBY_METRES = 1000
SUGGESTIONS_SHOWN = 5


@dataclass(frozen=True)
class Suggestion:
    saved: object
    metres: int
    after: object  # the stop it's closest to, or None when the day has no stops with a pin


def suggestions(saved_places, items, cities):
    """Saved places still waiting for a day, close to this day's stops, must-sees first.

    This is what stops a saved café being forgotten: when a day passes near it, the plan says so.
    A day without pinned stops yet gets the waiting places in its cities instead.
    """
    anchors = [
        item
        for item in items
        # Stops already done still show where the day goes; skipped ones don't.
        if item.status != ItineraryItem.Status.SKIPPED and item.place and item.place.has_location
    ]
    waiting = [saved for saved in saved_places if saved.status == "want"]
    found = []
    if anchors:
        for saved in waiting:
            if not saved.place.has_location:
                continue
            nearest, metres = None, None
            for item in anchors:
                distance = distance_metres(
                    saved.place.lat, saved.place.lon, item.place.lat, item.place.lon
                )
                if metres is None or distance < metres:
                    nearest, metres = item, distance
            if metres <= NEARBY_METRES:
                found.append(Suggestion(saved, round(metres), nearest))
    else:
        keys = [search_key(city.name_el, city.name_en) for city in cities]
        for saved in waiting:
            locality = search_key(saved.place.locality)
            if locality and any(locality in key or key in locality for key in keys):
                found.append(Suggestion(saved, 0, None))
    found.sort(key=lambda s: (not s.saved.must_see, s.metres, s.saved.place.display_name))
    return found[:SUGGESTIONS_SHOWN]
