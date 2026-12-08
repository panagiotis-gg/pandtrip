"""Putting a day's stops in the order with the least travel between them.

Only planned stops at a place with coordinates move. Flights, trains, ferries and coaches, stops
already done or skipped, and things without a place stay where they are and split the day into
stretches; each stretch is reordered on its own, starting from what comes before it (or where the
group stays) and heading towards what comes after it. Each stop keeps how long it lasts, and the
times are laid out again from the stretch's first start, with the travel between stops.
"""

import itertools
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace

from django.db import transaction
from django.utils.translation import gettext as _

from apps.changelog.models import ChangeLog
from apps.changelog.services import snapshot
from apps.core.geo import distance_metres

from . import routing
from .itinerary import ITEM_FIELDS, _record
from .models import ItineraryItem
from .services import StaleEdit, _require_editor

# Up to this many stops in a stretch, every order is tried; more, and a good one is searched for.
EXACT_LIMIT = 7
# Less than this saved isn't worth changing someone's plan for.
WORTH_METRES = 300


@dataclass
class Proposal:
    items: list  # every item of the day, in the new order, with new_starts_at / new_ends_at
    metres_before: int
    metres_after: int
    moved: int

    @property
    def saved_metres(self):
        return self.metres_before - self.metres_after

    @property
    def worth_it(self):
        return self.moved > 0 and self.saved_metres >= WORTH_METRES


def _point(item):
    place = item.place
    if place is None or place.lat is None or place.lon is None:
        return None
    return place


def movable(item):
    return (
        not item.is_transport
        and item.status == ItineraryItem.Status.PLANNED
        and _point(item) is not None
    )


def _metres(a, b):
    if a is None or b is None:
        return 0
    return distance_metres(a.lat, a.lon, b.lat, b.lon)


def _length(order, start, end):
    points = [start, *order, end]
    return sum(_metres(a, b) for a, b in itertools.pairwise(points))


def _best(points, start, end):
    """The order of points with the shortest path from start to end (either may be None)."""
    if len(points) <= 1:
        return list(points)
    if len(points) <= EXACT_LIMIT:
        return list(min(itertools.permutations(points), key=lambda o: _length(o, start, end)))
    # Nearest next stop, then undo crossings (2-opt) until nothing improves.
    left, order, here = list(points), [], start or points[0]
    while left:
        nearest = min(left, key=lambda p: _metres(here, p))
        order.append(nearest)
        left.remove(nearest)
        here = nearest
    improved = True
    while improved:
        improved = False
        for i in range(len(order) - 1):
            for j in range(i + 2, len(order) + 1):
                candidate = order[:i] + order[i:j][::-1] + order[j:]
                if _length(candidate, start, end) + 1 < _length(order, start, end):
                    order, improved = candidate, True
    return order


def _minutes(value):
    return value.hour * 60 + value.minute


def _at(day, minutes):
    return (datetime.combine(day, datetime.min.time()) + timedelta(minutes=minutes)).time()


def _travel_minutes(item, before):
    if before is None:
        return 0
    leg = routing.estimate(item.travel_mode, before, item.place)
    return math.ceil(leg.minutes / 5) * 5


def propose(items, *, stay=None):
    """The day in its best order. `items` are the day's items in their current order; `stay` is
    where the group sleeps (anything with lat and lon), the start of the day's first stretch."""
    result, stretch, before = [], [], stay
    for item in items:
        item.new_starts_at, item.new_ends_at = item.starts_at, item.ends_at

    def close(after):
        if not stretch:
            return
        start_at = _minutes(stretch[0].starts_at)
        order = _best([_point(item) for item in stretch], before, _point(after) if after else None)
        by_place = {}
        for item in stretch:
            by_place.setdefault(id(_point(item)), []).append(item)
        ordered = [by_place[id(point)].pop(0) for point in order]
        # The first stop starts when the stretch did; each next one after the way there.
        cursor, previous = start_at, None
        for item in ordered:
            cursor += _travel_minutes(item, previous)
            length = (_minutes(item.ends_at) - _minutes(item.starts_at)) % (24 * 60)
            if cursor + length >= 24 * 60:
                # Past midnight: keep the old times rather than spill into another day.
                ordered = list(stretch)
                for kept in ordered:
                    kept.new_starts_at, kept.new_ends_at = kept.starts_at, kept.ends_at
                break
            item.new_starts_at, item.new_ends_at = (
                _at(item.date, cursor),
                _at(item.date, cursor + length),
            )
            cursor += length
            previous = _point(item)
        result.extend(ordered)
        stretch.clear()

    for item in items:
        if movable(item):
            stretch.append(item)
            continue
        close(item)
        result.append(item)
        if _point(item) is not None:
            before = _point(item)
    close(None)

    # The first stretch counts from the stay; travel to a fixed item counts too.
    def length(order):
        points = [stay] if stay is not None else []
        points += [_point(item) for item in order if _point(item) is not None]
        return round(sum(_metres(a, b) for a, b in itertools.pairwise(points)))

    original = [item for item in items if item.status != ItineraryItem.Status.SKIPPED]
    proposed = [item for item in result if item.status != ItineraryItem.Status.SKIPPED]
    moved = sum(
        1
        for old, new in zip(items, result, strict=True)
        if old.pk != new.pk or new.new_starts_at != new.starts_at
    )
    return Proposal(
        items=result,
        metres_before=length(original),
        metres_after=length(proposed),
        moved=moved,
    )


def stay_for(trip, day, cities):
    """Where the group sleeps on that day, if anyone said, as a point."""
    for stop in trip.stops.all():
        if stop.city in cities and stop.has_stay and stop.starts_on <= day <= stop.ends_on:
            return SimpleNamespace(lat=stop.stay_lat, lon=stop.stay_lon)
    return None


@transaction.atomic
def apply(actor, trip, proposal, versions):
    """Save the new times. `versions` is what the person saw ({item id: version}); if any of the
    day's stops changed since, nothing is saved."""
    _require_editor(actor, trip)
    ids = [item.pk for item in proposal.items]
    current = {
        item.pk: item for item in ItineraryItem.objects.select_for_update().filter(pk__in=ids)
    }
    if set(current) != set(versions) or any(
        current[pk].version != version for pk, version in versions.items()
    ):
        raise StaleEdit(_("Someone changed this day in the meantime. Please check it again."))
    changed = []
    for proposed in proposal.items:
        item = current[proposed.pk]
        if (item.starts_at, item.ends_at) == (proposed.new_starts_at, proposed.new_ends_at):
            continue
        before = snapshot(item, ITEM_FIELDS)
        item.starts_at, item.ends_at = proposed.new_starts_at, proposed.new_ends_at
        item.version += 1
        item.save()
        _record(actor, item, ChangeLog.Action.UPDATE, before)
        changed.append(item)
    return changed
