from django.db.models import Max, Min
from django.shortcuts import get_object_or_404
from django.utils import timezone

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
