from django.db.models import Q
from django.shortcuts import get_object_or_404

from apps.core.text import search_key

from .models import SavedPlace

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


def search_saved(user, *, status="open", category="", text=""):
    places = saved_places_for(user).filter(status__in=STATUS_FILTERS.get(status, ()))
    if category:
        places = places.filter(category=category)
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
