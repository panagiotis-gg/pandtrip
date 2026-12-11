"""Applies changes a phone made, possibly offline, in the order it made them.

Each change says which version of the record it started from. If someone else changed the record
since, the change isn't applied: the answer is a conflict with the record as it is now, and the
phone asks the person which to keep. Changes to different records never conflict. Every change
carries an id chosen by the phone, and its answer is kept, so sending it twice applies it once.
"""

import uuid
from datetime import date, datetime, time

from django.db import IntegrityError, transaction
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext as _

from apps.places import services as place_services
from apps.places.models import SavedPlace
from apps.trips import itinerary, selectors
from apps.trips import services as trip_services
from apps.trips.models import ItineraryItem, JournalEntry

from .models import LocationPin, SyncOp
from .snapshot import packing_data, pin_data

MAX_OPS = 200
NOTE_LIMIT = 5000


class Rejected(Exception):
    pass


def _uuid(value):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as error:
        raise Rejected(_("This change couldn't be read.")) from error


def _int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise Rejected(_("This change couldn't be read."))
    return value


def _text(value, limit=NOTE_LIMIT):
    if not isinstance(value, str):
        raise Rejected(_("This change couldn't be read."))
    return value[:limit]


def _clock(value):
    try:
        return time.fromisoformat(_text(value, 8))
    except ValueError as error:
        raise Rejected(_("This change couldn't be read.")) from error


def _item(user, op):
    """A stop on one of this person's trips, or a rejection that reveals nothing."""
    item = (
        ItineraryItem.objects.filter(pk=_int(op.get("item_id")), trip__in=selectors.trips_for(user))
        .select_related("trip", "place", "saved_place")
        .first()
    )
    if item is None:
        raise Rejected(_("This stop is no longer in the plan."))
    return item


def _saved(user, op):
    saved = (
        SavedPlace.objects.filter(pk=_int(op.get("saved_id")), user=user)
        .select_related("place")
        .first()
    )
    if saved is None:
        raise Rejected(_("This place is no longer on your list."))
    return saved


def _trip(user, op):
    trip = selectors.trips_for(user).filter(pk=_int(op.get("trip_id"))).first()
    if trip is None:
        raise Rejected(_("This trip is no longer yours to see."))
    return trip


def _day(trip, op):
    try:
        day = date.fromisoformat(_text(op.get("date"), 10))
    except ValueError as error:
        raise Rejected(_("This change couldn't be read.")) from error
    if day not in itinerary.trip_days(trip):
        raise Rejected(_("That day isn't part of this trip."))
    return day


def _packing_item(trip, op):
    found = trip.packing.all()
    if op.get("item_id") is not None:
        item = found.filter(pk=_int(op.get("item_id"))).first()
    else:
        item = found.filter(client_id=_uuid(op.get("client_id"))).first()
    if item is None:
        raise Rejected(_("This is no longer on the packing list."))
    return item


def _journal(user, op):
    """A day's journal. The phone says which text it started from; if someone else has written
    something different since, it's a conflict, and the person chooses which to keep."""
    trip = _trip(user, op)
    day = _day(trip, op)
    text, base = _text(op.get("text"), 4000), _text(op.get("base") or "", 4000)
    entry = JournalEntry.objects.select_for_update().filter(trip=trip, date=day).first()
    current = entry.text if entry else ""
    if current.strip() not in (base.strip(), text.strip()):
        return "conflict", {"text": current}
    trip_services.save_journal(user, trip, day, text)
    return "applied", {"text": text.strip()}


def _item_state(item):
    item.refresh_from_db()
    return {
        "version": item.version,
        "status": item.status,
        "note": item.note,
        "starts_at": item.starts_at.strftime("%H:%M"),
        "ends_at": item.ends_at.strftime("%H:%M"),
    }


def _saved_state(saved):
    saved.refresh_from_db()
    return {"version": saved.version, "status": saved.status, "note": saved.note}


def _apply(user, op):
    kind = op.get("kind")
    version = op.get("version")
    if kind == "item_done":
        item = _item(user, op)
        try:
            itinerary.set_done(user, item, version=_int(version), done=bool(op.get("done")))
        except trip_services.StaleEdit:
            return "conflict", _item_state(item)
        return "applied", _item_state(item)
    if kind == "item_note":
        item = _item(user, op)
        try:
            itinerary.update_item(
                user,
                item,
                version=_int(version),
                date=item.date,
                starts_at=item.starts_at,
                ends_at=item.ends_at,
                title=item.title,
                note=_text(op.get("note")),
            )
        except trip_services.StaleEdit:
            return "conflict", _item_state(item)
        return "applied", _item_state(item)
    if kind == "item_time":
        item = _item(user, op)
        try:
            itinerary.update_item(
                user,
                item,
                version=_int(version),
                date=item.date,
                starts_at=_clock(op.get("starts_at")),
                ends_at=_clock(op.get("ends_at")),
                title=item.title,
                note=item.note,
            )
        except trip_services.StaleEdit:
            return "conflict", _item_state(item)
        return "applied", _item_state(item)
    if kind in ("item_skip", "item_restore"):
        item = _item(user, op)
        action = itinerary.skip_item if kind == "item_skip" else itinerary.restore_item
        try:
            action(user, item, version=_int(version))
        except trip_services.StaleEdit:
            return "conflict", _item_state(item)
        return "applied", _item_state(item)
    if kind == "item_delay":
        item = _item(user, op)
        try:
            itinerary.delay_from(user, item, version=_int(version), minutes=_int(op.get("minutes")))
        except trip_services.StaleEdit:
            return "conflict", _item_state(item)
        return "applied", _item_state(item)
    if kind == "place_status" and op.get("trip_id"):
        # A place someone else on the trip shared: anyone who can change the trip marks it.
        trip = _trip(user, op)
        if not selectors.membership_of(user, trip).can_edit:
            raise Rejected(_("You can view this trip but not change it."))
        saved = selectors.shared_place(user, trip, _int(op.get("saved_id")))
        if saved is None:
            raise Rejected(_("This place is no longer shared with the trip."))
        try:
            place_services.set_shared_status(
                user, saved, version=_int(version), status=_text(op.get("status"), 20)
            )
        except place_services.StaleEdit:
            return "conflict", _saved_state(saved)
        except place_services.PlaceError as error:
            raise Rejected(str(error)) from error
        return "applied", _saved_state(saved)
    if kind == "place_status":
        saved = _saved(user, op)
        try:
            place_services.set_status(
                user, saved, version=_int(version), status=_text(op.get("status"), 20)
            )
        except place_services.StaleEdit:
            return "conflict", _saved_state(saved)
        return "applied", _saved_state(saved)
    if kind == "place_note":
        saved = _saved(user, op)
        try:
            place_services.set_note(user, saved, version=_int(version), note=_text(op.get("note")))
        except place_services.StaleEdit:
            return "conflict", _saved_state(saved)
        return "applied", _saved_state(saved)
    if kind == "journal":
        return _journal(user, op)
    if kind == "packing_add":
        trip = _trip(user, op)
        item = trip_services.add_packing_item(
            user, trip, _text(op.get("text"), 100), client_id=_uuid(op.get("client_id"))
        )
        return "applied", packing_data(item)
    if kind == "packing_toggle":
        # One shared list where ticking is all there is: the latest tick wins.
        trip = _trip(user, op)
        item = _packing_item(trip, op)
        trip_services.set_packed(user, item, packed=bool(op.get("packed")))
        item.refresh_from_db()
        return "applied", packing_data(item)
    if kind == "pin_add":
        return "applied", pin_data(_add_pin(user, op))
    if kind == "pin_update":
        return "applied", pin_data(_update_pin(user, op))
    if kind == "pin_remove":
        LocationPin.objects.filter(user=user, client_id=_uuid(op.get("client_id"))).delete()
        return "applied", {}
    raise Rejected(_("This change couldn't be read."))


def _coordinates(op):
    try:
        lat, lon = float(op.get("lat")), float(op.get("lon"))
    except (TypeError, ValueError) as error:
        raise Rejected(_("This change couldn't be read.")) from error
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise Rejected(_("This change couldn't be read."))
    return lat, lon


def _update_pin(user, op):
    """Move, rename or change the kind of a pin. Pins are personal, so the latest change wins."""
    pin = LocationPin.objects.filter(user=user, client_id=_uuid(op.get("client_id"))).first()
    if pin is None:
        raise Rejected(_("That pin is no longer there."))
    if "lat" in op or "lon" in op:
        pin.lat, pin.lon = _coordinates(op)
        pin.accuracy = None
    if "label" in op:
        pin.label = _text(op.get("label") or "", 100)
    if op.get("kind_of_pin") in LocationPin.Kind.values:
        pin.kind = op["kind_of_pin"]
    pin.save()
    return pin


def _add_pin(user, op):
    client_id = _uuid(op.get("client_id"))
    existing = LocationPin.objects.filter(client_id=client_id).first()
    if existing is not None:
        if existing.user_id != user.pk:
            raise Rejected(_("This change couldn't be read."))
        return existing
    lat, lon = _coordinates(op)
    kind = op.get("kind_of_pin") if op.get("kind_of_pin") in LocationPin.Kind.values else "other"
    trip_id = op.get("trip_id")
    trip = None
    if trip_id is not None:
        trip = selectors.trips_for(user).filter(pk=_int(trip_id)).first()
    saved_at = parse_datetime(str(op.get("saved_at") or "")) or datetime.now().astimezone()
    accuracy = op.get("accuracy")
    return LocationPin.objects.create(
        user=user,
        trip=trip,
        kind=kind,
        label=_text(op.get("label") or "", 100),
        lat=lat,
        lon=lon,
        accuracy=round(accuracy) if isinstance(accuracy, int | float) and accuracy >= 0 else None,
        saved_at=saved_at,
        client_id=client_id,
    )


def apply_one(user, op):
    """Apply one change and remember the answer, or return the answer given the first time."""
    if not isinstance(op, dict):
        return {"op_id": None, "status": "rejected", "message": _("This change couldn't be read.")}
    try:
        op_id = _uuid(op.get("op_id"))
    except Rejected as error:
        return {"op_id": op.get("op_id"), "status": "rejected", "message": str(error)}
    earlier = SyncOp.objects.filter(user=user, op_id=op_id).first()
    if earlier is not None:
        return earlier.result
    try:
        with transaction.atomic():
            status, current = _apply(user, op)
            result = {"op_id": str(op_id), "status": status, "current": current}
            SyncOp.objects.create(user=user, op_id=op_id, result=result)
    except Rejected as error:
        result = {"op_id": str(op_id), "status": "rejected", "message": str(error)}
    except (trip_services.TripError, place_services.PlaceError) as error:
        result = {"op_id": str(op_id), "status": "rejected", "message": str(error)}
    except IntegrityError:
        # The same change arrived twice at once; the other request has answered it.
        earlier = SyncOp.objects.filter(user=user, op_id=op_id).first()
        result = earlier.result if earlier else {"op_id": str(op_id), "status": "retry"}
    return result


def apply_all(user, ops):
    return [apply_one(user, op) for op in ops[:MAX_OPS]]
