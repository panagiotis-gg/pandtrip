"""How long it takes to get from one stop to the next, by each way of travelling.

Without any setup, times are estimates from the straight-line distance, stretched because streets
wind, at a typical city speed for each mode. With an openrouteservice key (free, set as
ORS_API_KEY), walking, cycling and driving use real routes instead. Public transport stays an
estimate either way: no free routing service covers every city, so the app always offers Google
Maps for the real connection.
"""

import hashlib
import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.geo import distance_metres

logger = logging.getLogger(__name__)


class Mode(models.TextChoices):
    WALK = "walk", _("On foot")
    TRANSIT = "transit", _("Public transport")
    BIKE = "bike", _("Bicycle")
    CAR = "car", _("Car")
    RIDE = "ride", _("Taxi or ride-hailing")


@dataclass(frozen=True)
class Speed:
    metres_per_minute: float
    detour: float
    # Time before moving: waiting for a bus, a ride arriving, finding parking.
    overhead_minutes: int


# Typical door-to-door speeds in a city.
SPEEDS = {
    Mode.WALK: Speed(75, 1.3, 0),  # 4.5 km/h
    Mode.BIKE: Speed(250, 1.3, 2),  # 15 km/h
    Mode.TRANSIT: Speed(300, 1.4, 8),  # 18 km/h, plus walking to the stop and waiting
    Mode.CAR: Speed(400, 1.4, 5),  # 24 km/h in traffic, plus parking
    Mode.RIDE: Speed(400, 1.4, 6),  # the same, plus the ride arriving
}

ORS_PROFILES = {Mode.WALK: "foot-walking", Mode.BIKE: "cycling-regular", Mode.CAR: "driving-car"}
GOOGLE_MODES = {
    Mode.WALK: "walking",
    Mode.TRANSIT: "transit",
    Mode.BIKE: "bicycling",
    Mode.CAR: "driving",
    Mode.RIDE: "driving",
}
CACHE_SECONDS = 7 * 24 * 3600

SOURCE_ESTIMATE = "estimate"
SOURCE_ROUTE = "route"


@dataclass(frozen=True)
class Leg:
    minutes: int
    metres: int
    source: str


def estimate(mode, a, b):
    """A rough time from straight-line distance. Needs both places' coordinates."""
    speed = SPEEDS[Mode(mode)]
    metres = distance_metres(a.lat, a.lon, b.lat, b.lon) * speed.detour
    minutes = metres / speed.metres_per_minute
    if minutes >= 1:
        minutes += speed.overhead_minutes
    return Leg(minutes=round(minutes), metres=round(metres), source=SOURCE_ESTIMATE)


def _route(profile, a, b):
    """A real route from openrouteservice, or None if it isn't set up or doesn't answer."""
    key = settings.ORS_API_KEY
    if not key:
        return None
    points = [[a.lon, a.lat], [b.lon, b.lat]]
    cache_key = "ors:" + hashlib.sha256(f"{profile}:{points}".encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return Leg(**cached)
    request = urllib.request.Request(  # noqa: S310 (a fixed https address)
        f"https://api.openrouteservice.org/v2/directions/{profile}",
        data=json.dumps({"coordinates": points}).encode(),
        headers={"Authorization": key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:  # noqa: S310
            summary = json.load(response)["routes"][0]["summary"]
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError) as error:
        logger.warning("Route lookup failed: %s", error)
        return None
    leg = Leg(
        minutes=max(1, round(summary.get("duration", 0) / 60)),
        metres=round(summary.get("distance", 0)),
        source=SOURCE_ROUTE,
    )
    cache.set(cache_key, leg.__dict__, CACHE_SECONDS)
    return leg


def travel(mode, a, b):
    """The best answer available for getting from place a to place b, or None without pins."""
    if not (a and b and a.has_location and b.has_location):
        return None
    profile = ORS_PROFILES.get(Mode(mode))
    leg = _route(profile, a, b) if profile else None
    if leg is not None and mode in (Mode.CAR, Mode.RIDE):
        leg = Leg(leg.minutes + SPEEDS[Mode(mode)].overhead_minutes, leg.metres, leg.source)
    return leg or estimate(mode, a, b)


def _point(place):
    if place.has_location:
        return f"{place.lat},{place.lon}"
    return ", ".join(filter(None, (place.name, place.address, place.locality)))


def directions_url(mode, a, b):
    """Google Maps directions for this leg, which opens the app on a phone when installed."""
    params = {"api": 1, "destination": _point(b), "travelmode": GOOGLE_MODES[Mode(mode)]}
    if a is not None:
        params["origin"] = _point(a)
    return "https://www.google.com/maps/dir/?" + urlencode(params)


def ride_url(b):
    """Opens Uber with the stop as the destination, where Uber runs. None without a pin."""
    if not b.has_location:
        return None
    return "https://m.uber.com/ul/?" + urlencode(
        {
            "action": "setPickup",
            "pickup": "my_location",
            "dropoff[latitude]": b.lat,
            "dropoff[longitude]": b.lon,
            "dropoff[nickname]": b.name,
        }
    )
