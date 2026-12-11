from django.db.models import Max, Min
from django.shortcuts import get_object_or_404
from django.utils import timezone

from apps.core.text import search_key
from apps.places.models import SavedPlace

from .models import Trip


def trips_for(user):
    """Every read of a trip starts here, so someone who leaves loses access at once."""
    return (
        Trip.objects.filter(
            deleted_at__isnull=True, members__user=user, members__left_at__isnull=True
        )
        .annotate(starts_on=Min("stops__starts_on"), ends_on=Max("stops__ends_on"))
        .order_by("starts_on", "id")
    )


def with_dates(trip):
    """A trip with its first and last day, read without checking who asks: only for the page a
    shared invitation link opens, which shows just the name, dates and owner."""
    return (
        Trip.objects.filter(pk=trip.pk)
        .annotate(starts_on=Min("stops__starts_on"), ends_on=Max("stops__ends_on"))
        .get()
    )


def trip_for(user, pk):
    """One of the user's trips, or 404, so other people's trips look like they don't exist."""
    return get_object_or_404(trips_for(user), pk=pk)


def membership_of(user, trip):
    return trip.members.filter(user=user, left_at__isnull=True).first()


def active_members(trip):
    return trip.members.filter(left_at__isnull=True).select_related("user")


def stops_of(trip):
    return trip.stops.select_related("city")


def split_by_date(trips, today=None):
    """Trips still to come or under way, soonest first, and past ones, most recent first."""
    today = today or timezone.localdate()
    current = [trip for trip in trips if trip.ends_on >= today]
    past = sorted(
        (trip for trip in trips if trip.ends_on < today), key=lambda t: t.ends_on, reverse=True
    )
    return current, past


def default_city(user):
    """Where the next or current trip starts, as a sensible place to search in."""
    current, _past = split_by_date(list(trips_for(user)))
    if not current:
        return ""
    stop = stops_of(current[0]).first()
    return stop.city.display_name if stop else ""


def city_keys(trip):
    """The trip's cities in the plain form place localities are compared in."""
    return [
        search_key(stop.city.name_el, stop.city.name_en)
        for stop in trip.stops.select_related("city")
    ]


def in_cities(place, keys):
    """Whether a place is in one of the cities, by its locality, the same rule the plan uses."""
    locality = search_key(place.locality)
    return bool(locality) and any(locality in key or key in locality for key in keys)


def shared_places(trip, *, viewer, with_visited=False):
    """What the others on the trip saved in its cities and still want to see, once per place.
    with_visited adds the ones already visited, last, so the group sees them ticked.

    Places the viewer saved too are left out: their own copy already shows. Only for people who
    share, and never their notes or tags, which stay private.
    """
    sharing = trip.members.filter(left_at__isnull=True, share_places=True).exclude(user=viewer)
    keys = city_keys(trip)
    if not keys:
        return []
    own = set(SavedPlace.objects.filter(user=viewer).values_list("place_id", flat=True))
    found, seen = [], set()
    candidates = (
        SavedPlace.objects.filter(
            user_id__in=sharing.values("user_id"),
            status__in=[*SavedPlace.OPEN_STATUSES, SavedPlace.Status.VISITED]
            if with_visited
            else SavedPlace.OPEN_STATUSES,
        )
        .select_related("place", "user")
        .order_by("-must_see", "place__name", "id")
    )
    for saved in candidates:
        if saved.place_id in own or saved.place_id in seen or not in_cities(saved.place, keys):
            continue
        seen.add(saved.place_id)
        found.append(saved)
    found.sort(key=lambda saved: saved.status == SavedPlace.Status.VISITED)
    return found


def shared_place(user, trip, saved_pk):
    """One place someone else on the trip shares with this user, or one they put in the trip's
    plan, which everyone on it sees anyway; else None."""
    shared = shared_places(trip, viewer=user, with_visited=True)
    found = next((saved for saved in shared if saved.pk == saved_pk), None)
    if found is None:
        item = (
            trip.items.filter(saved_place_id=saved_pk)
            .exclude(saved_place__user=user)
            .select_related("saved_place__place", "saved_place__user")
            .first()
        )
        found = item.saved_place if item else None
    return found


def shared_with(user, saved_pk):
    """A place someone shares with this user through any of their trips: (saved, trip) or None."""
    for trip in trips_for(user):
        saved = shared_place(user, trip, saved_pk)
        if saved is not None:
            return saved, trip
    return None


def travels(user):
    """Where the person has been: the cities of their past trips and the places they marked
    visited, grouped by country and city, with a point for the map where one is known."""
    from apps.places.models import SavedPlace

    today = timezone.localdate()
    cities = {}

    def entry(country, city):
        key = (search_key(country) or "?", search_key(city))
        return cities.setdefault(
            key, {"country": country, "city": city, "visited": 0, "points": [], "trips": set()}
        )

    # Saved places often don't say their country: take it from a trip city of the same name.
    countries_by_city = {}
    for trip in trips_for(user):
        for stop in trip.stops.select_related("city"):
            for name in (stop.city.name_el, stop.city.name_en):
                if name and stop.city.country:
                    countries_by_city[search_key(name)] = stop.city.country

    for trip in trips_for(user).filter(ends_on__lt=today):
        for stop in trip.stops.select_related("city"):
            found = entry(stop.city.country, stop.city.display_name)
            found["trips"].add(trip.pk)
            if stop.has_stay:
                found["points"].append((stop.stay_lat, stop.stay_lon))
    visited = SavedPlace.objects.filter(user=user, status=SavedPlace.Status.VISITED).select_related(
        "place"
    )
    for saved in visited:
        place = saved.place
        if not place.locality:
            continue
        key_city = search_key(place.locality)
        match = next(
            (
                value
                for (_c, city), value in cities.items()
                if city and (city in key_city or key_city in city)
            ),
            None,
        )
        country = place.country or next(
            (
                known
                for city, known in countries_by_city.items()
                if city in key_city or key_city in city
            ),
            "",
        )
        found = match or entry(country, place.locality)
        found["visited"] += 1
        if place.lat is not None:
            found["points"].append((place.lat, place.lon))
    result = []
    for found in cities.values():
        points = found.pop("points")
        found["lat"] = sum(p[0] for p in points) / len(points) if points else None
        found["lon"] = sum(p[1] for p in points) / len(points) if points else None
        found["trips"] = len(found["trips"])
        result.append(found)
    countries = {}
    for found in result:
        country = countries.setdefault(
            search_key(found["country"]) or "?",
            {"name": found["country"], "cities": [], "visited": 0},
        )
        country["cities"].append(found)
        country["visited"] += found["visited"]
    ordered = sorted(countries.values(), key=lambda c: (-len(c["cities"]), c["name"]))
    for country in ordered:
        country["cities"].sort(key=lambda c: (-c["visited"], c["city"]))
    return ordered
