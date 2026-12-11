"""Everything a phone keeps so the travel day works without a connection.

It's built on the server and stored whole in the phone's IndexedDB. Only what a trip needs goes in:
current and upcoming trips with their plans, the person's saved places still to visit or already
visited, the places others on those trips share (without their notes), and their pins. Logging
out wipes it from the phone.
"""

from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.places.models import SavedPlace
from apps.trips import itinerary, routing, selectors, weather
from apps.trips.models import ItineraryItem

from .models import LocationPin

FORMAT = 1


def _time(value):
    return value.strftime("%H:%M")


def _place(place):
    if place is None:
        return None
    return {
        "name": place.display_name,
        "lat": place.lat,
        "lon": place.lon,
        "address": place.address,
        "locality": place.locality,
        "opening_hours": place.opening_hours,
        "directions_url": place.directions_url,
        "open_url": place.open_url,
    }


def _transport(item):
    """For a flight, train, ferry or coach: when to leave, be there and be out again."""
    if not item.is_transport:
        return None
    return {
        "kind": item.kind,
        "kind_label": item.get_kind_display(),
        "reference": item.reference,
        "origin": item.origin,
        "destination": item.destination,
        "leave_at": _time(item.leave_at) if item.access_minutes else None,
        "access_minutes": item.access_minutes,
        "access_mode_label": item.get_travel_mode_display(),
        "at_terminal": _time(item.at_terminal),
        "buffer_minutes": item.buffer,
        "out_at": _time(item.out_at),
        "next_day": item.arrives_next_day,
    }


def _details_url(user, trip, saved):
    """Where tapping a stop opens its place: the person's own page for it, or the trip's."""
    if saved is None:
        return None
    if saved.user_id == user.pk:
        return reverse("places:detail", args=[saved.pk])
    return reverse("trips:shared_place", args=[trip.pk, saved.pk])


def _items(user, trip, day, items, can_edit):
    itinerary.refresh_legs(items)
    warnings = itinerary.day_warnings(items)
    planned = [item for item in items if item.status != ItineraryItem.Status.SKIPPED]
    previous = {b.pk: a for a, b in zip(planned, planned[1:], strict=False)}
    result = []
    for item in items:
        before = previous.get(item.pk)
        leg = None
        if before is not None and item.place is not None:
            leg = {
                "mode": item.travel_mode,
                "mode_label": item.get_travel_mode_display(),
                "minutes": item.leg_minutes,
                "metres": item.leg_metres,
                "estimated": item.leg_source == routing.SOURCE_ESTIMATE,
                "directions_url": routing.directions_url(
                    item.travel_mode, before.place, item.place
                ),
                "ride_url": routing.ride_url(item.place)
                if item.travel_mode == routing.Mode.RIDE
                else None,
            }
        result.append(
            {
                "id": item.pk,
                "version": item.version,
                "date": item.date.isoformat(),
                "starts_at": _time(item.starts_at),
                "ends_at": _time(item.ends_at),
                "name": item.display_name,
                "note": item.note,
                "status": item.status,
                "saved_place_id": item.saved_place_id,
                "place": _place(item.place),
                "transport": _transport(item),
                "leg": leg,
                "warnings": warnings.get(item.pk, []),
                "can_edit": can_edit,
                "details_url": _details_url(user, trip, item.saved_place),
            }
        )
    return result


def _trip(user, trip):
    can_edit = selectors.membership_of(user, trip).can_edit
    items = list(trip.items.select_related("place", "saved_place"))
    stops = list(selectors.stops_of(trip))
    journal = {entry.date: entry.text for entry in trip.journal.all()}
    days = []
    for day, cities in itinerary.trip_days(trip).items():
        todays = [item for item in items if item.date == day]
        days.append(
            {
                "date": day.isoformat(),
                "cities": [city.display_name for city in cities],
                "weather": weather.day_spot(cities, stops, todays),
                "journal": journal.get(day, ""),
                "items": _items(user, trip, day, todays, can_edit),
            }
        )
    return {
        "id": trip.pk,
        "name": trip.name,
        "stays": [
            {
                "stop_id": stop.pk,
                "city": stop.city.display_name,
                "starts_on": stop.starts_on.isoformat(),
                "ends_on": stop.ends_on.isoformat(),
                "name": stop.stay_name,
                "lat": stop.stay_lat,
                "lon": stop.stay_lon,
            }
            for stop in trip.stops.select_related("city")
        ],
        "starts_on": trip.starts_on.isoformat(),
        "ends_on": trip.ends_on.isoformat(),
        "can_edit": can_edit,
        "days": days,
        "packing": [packing_data(item) for item in trip.packing.all()],
    }


def _saved(saved):
    place = saved.place
    return {
        "id": saved.pk,
        "version": saved.version,
        "status": saved.status,
        "status_label": saved.get_status_display(),
        "name": place.display_name,
        "category": saved.category,
        "category_label": saved.get_category_display(),
        "url": reverse("places:detail", args=[saved.pk]),
        "locality": place.locality,
        "lat": place.lat,
        "lon": place.lon,
        "must_see": saved.must_see,
        "note": saved.note,
        "tags": saved.tags,
        "opening_hours": place.opening_hours,
        "directions_url": place.directions_url,
        "card_url": reverse("places:card", args=[saved.pk]),
    }


def _shared(saved, trip):
    """A place someone else on the trip saved: what it is and who saved it, without their note
    or tags, which stay private."""
    place = saved.place
    by = saved.user.display_name
    return {
        "id": saved.pk,
        # Anyone on the trip may mark it visited, so the phone needs its version too.
        "version": saved.version,
        "status": saved.status,
        "status_label": _("Saved by %(name)s") % {"name": by},
        "shared_by": by,
        "trip_id": trip.pk,
        "name": place.display_name,
        "category": saved.category,
        "category_label": saved.get_category_display(),
        "url": reverse("trips:shared_place", args=[trip.pk, saved.pk]),
        "card_url": reverse("places:card", args=[saved.pk]),
        "locality": place.locality,
        "lat": place.lat,
        "lon": place.lon,
        "must_see": saved.must_see,
        "note": "",
        "tags": [],
        "opening_hours": place.opening_hours,
        "directions_url": place.directions_url,
    }


def _shared_places(user, trips):
    found, seen = [], set()
    for trip in trips:
        for saved in selectors.shared_places(trip, viewer=user, with_visited=True):
            if saved.pk not in seen:
                seen.add(saved.pk)
                found.append(_shared(saved, trip))
    return found


def packing_data(item):
    return {
        "id": item.pk,
        "client_id": str(item.client_id) if item.client_id else None,
        "text": item.text,
        "packed": item.packed,
    }


def pin_data(pin):
    return {
        "client_id": str(pin.client_id),
        "kind": pin.kind,
        "label": pin.label,
        "lat": pin.lat,
        "lon": pin.lon,
        "accuracy": pin.accuracy,
        "saved_at": pin.saved_at.isoformat(),
        "trip_id": pin.trip_id,
    }


def build(user):
    with translation.override(user.locale):
        current, _past = selectors.split_by_date(list(selectors.trips_for(user)))
        places = (
            SavedPlace.objects.filter(user=user)
            .exclude(status=SavedPlace.Status.DISMISSED)
            .select_related("place")
        )
        return {
            "format": FORMAT,
            "user_id": user.pk,
            "language": user.locale,
            "built_at": timezone.now().isoformat(),
            "trips": [_trip(user, trip) for trip in current],
            "places": [_saved(saved) for saved in places] + _shared_places(user, current),
            "pins": [pin_data(pin) for pin in LocationPin.objects.filter(user=user)],
        }
