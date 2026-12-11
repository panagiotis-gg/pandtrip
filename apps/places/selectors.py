from django.db.models import Count, Q
from django.shortcuts import get_object_or_404

from apps.core.text import search_key

from .models import Category, SavedPlace

# The list's status filter. "open" is the default, because the app exists to keep those in view.
STATUS_FILTERS = {
    "open": SavedPlace.OPEN_STATUSES,
    "visited": (SavedPlace.Status.VISITED,),
    "dismissed": (SavedPlace.Status.DISMISSED,),
    "all": tuple(SavedPlace.Status),
}


def saved_places_for(user):
    """Every read of saved places starts here: a person only ever sees their own."""
    return SavedPlace.objects.filter(user=user).select_related("place")


def saved_place_for(user, pk):
    return get_object_or_404(saved_places_for(user), pk=pk)


NO_CITY = "-"


def search_saved(user, *, status="open", category="", text="", city=""):
    places = saved_places_for(user).filter(status__in=STATUS_FILTERS.get(status, ()))
    if category:
        places = places.filter(category=category)
    if city == NO_CITY:
        places = places.filter(place__locality="")
    elif city:
        places = places.filter(place__locality=city)
    for word in search_key(text).split():
        # A tag counts as a match too, compared in the same plain form as names.
        places = places.filter(Q(place__search_key__contains=word) | Q(tags_key__contains=word))
    return places


def counts_by_status(user):
    counts = dict.fromkeys(STATUS_FILTERS, 0)
    for status in saved_places_for(user).values_list("status", flat=True):
        for name, statuses in STATUS_FILTERS.items():
            if status in statuses:
                counts[name] += 1
    return counts


def cities_of(user, *, status="open"):
    """The cities the person's places are in, busiest first, as (city, count). Places without a
    city, such as ones kept as in Google Maps, are counted under NO_CITY."""
    rows = (
        saved_places_for(user)
        .filter(status__in=STATUS_FILTERS.get(status, ()))
        .values("place__locality")
        .annotate(count=Count("id"))
    )
    cities = sorted(
        ((row["place__locality"] or NO_CITY, row["count"]) for row in rows),
        key=lambda pair: (pair[0] == NO_CITY, -pair[1], pair[0]),
    )
    return cities


def by_category(places, *, saved=lambda entry: entry):
    """The places in sections by category (food, sights, museums…), in a fixed order, keeping the
    list's own order within each: [(category, its label, [places])]."""
    groups = {value: [] for value in Category.values}
    for entry in places:
        groups.setdefault(saved(entry).category, []).append(entry)
    labels = dict(Category.choices)
    return [(value, labels.get(value, value), found) for value, found in groups.items() if found]


def by_city(places, *, saved=lambda entry: entry, no_city=""):
    """The places by city, then by category within each: [(city, how many, [(category, label,
    [places])])]. Cities in alphabetical order; places with no city last, under `no_city`."""
    cities = {}
    for entry in places:
        locality = (saved(entry).place.locality or "").strip()
        key = search_key(locality) if locality else ""
        cities.setdefault(key, [locality, []])[1].append(entry)
    ordered = sorted(cities.items(), key=lambda item: (item[0] == "", item[0]))
    return [
        (name or no_city, len(found), by_category(found, saved=saved))
        for _key, (name, found) in ordered
    ]
