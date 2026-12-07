"""Google ratings for saved places, from Google's Places API (New).

Google's terms allow keeping a place's Google id but not its rating, so ratings are asked for each
time they're shown and never stored. Every lookup is one billable request in Google's
"Place Details Enterprise" or "Text Search Enterprise" group, which has 1,000 free a month. The
whole app stops at settings.GOOGLE_RATINGS_PER_DAY a day, so it stays inside that allowance.
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .models import GoogleUsage, Place

logger = logging.getLogger(__name__)

TIMEOUT = 8
DETAILS_URL = "https://places.googleapis.com/v1/places/"
SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
FIELDS = "rating,userRatingCount,googleMapsUri"
# Within this distance of the place's known position, a search result counts as the same place.
SEARCH_RADIUS_METRES = 300.0


@dataclass(frozen=True)
class Rating:
    stars: float
    count: int
    url: str

    @property
    def stars_text(self):
        full = min(5, max(0, round(self.stars)))
        return "★" * full + "☆" * (5 - full)


class Unavailable(Exception):
    """No key, today's allowance used up, or Google didn't answer."""


def enabled():
    return bool(settings.GOOGLE_PLACES_API_KEY)


def left_today():
    if not enabled():
        return 0
    used = GoogleUsage.objects.filter(day=timezone.localdate()).values_list("count", flat=True)
    return max(0, settings.GOOGLE_RATINGS_PER_DAY - (used[0] if used else 0))


def _spend():
    """Count one billable request, or refuse when today's allowance is used up."""
    with transaction.atomic():
        usage, _created = GoogleUsage.objects.select_for_update().get_or_create(
            day=timezone.localdate()
        )
        if usage.count >= settings.GOOGLE_RATINGS_PER_DAY:
            raise Unavailable("daily allowance used")
        GoogleUsage.objects.filter(pk=usage.pk).update(count=F("count") + 1)


def _call(url, *, fields, body=None):
    headers = {
        "X-Goog-Api-Key": settings.GOOGLE_PLACES_API_KEY,
        "X-Goog-FieldMask": fields,
        "Accept": "application/json",
    }
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)  # noqa: S310 (fixed https)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        logger.warning("Google Places request failed: %s", error)
        raise Unavailable(str(error)) from error


def _rating(data):
    if not data or data.get("rating") is None:
        return None
    return Rating(
        stars=float(data["rating"]),
        count=int(data.get("userRatingCount") or 0),
        url=str(data.get("googleMapsUri") or ""),
    )


def _search(place):
    """Find the place on Google by name near where it is, with its rating in the same request."""
    body = {"textQuery": ", ".join(filter(None, (place.name, place.address, place.locality)))}
    if place.has_location:
        body["locationBias"] = {
            "circle": {
                "center": {"latitude": place.lat, "longitude": place.lon},
                "radius": SEARCH_RADIUS_METRES,
            }
        }
    body["pageSize"] = 1
    fields = "places.id," + ",".join(f"places.{name}" for name in FIELDS.split(","))
    data = _call(SEARCH_URL, fields=fields, body=body)
    found = (data.get("places") or [None])[0]
    if not found:
        return None
    if found.get("id"):
        Place.objects.filter(pk=place.pk).update(google_place_id=found["id"][:300])
        place.google_place_id = found["id"][:300]
    return _rating(found)


def for_place(place):
    """The place's Google rating now, or None when Google has none. Raises Unavailable."""
    if not enabled():
        raise Unavailable("no key")
    if not place.has_location and not place.google_place_id:
        # Without a position a name alone matches too many places to trust.
        return None
    _spend()
    if place.google_place_id:
        quoted = urllib.parse.quote(place.google_place_id, safe="")
        return _rating(_call(DETAILS_URL + quoted, fields=FIELDS))
    return _search(place)
