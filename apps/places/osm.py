"""Place search through OpenStreetMap's Nominatim service.

Nominatim's usage policy, which this follows: at most one request a second, an identifying
User-Agent, results cached, attribution shown, and no search-as-you-type. See
https://operations.osmfoundation.org/policies/nominatim/
"""

import hashlib
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache

from .models import Category

logger = logging.getLogger(__name__)

CACHE_SECONDS = 24 * 3600
RESULT_LIMIT = 8
_lock = threading.Lock()
_last_request = 0.0


class SearchUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Found:
    osm_type: str
    osm_id: int
    name: str
    name_el: str
    name_en: str
    category: str
    lat: float
    lon: float
    address: str
    locality: str
    country: str
    opening_hours: str
    website: str
    wikidata: str = ""
    wikipedia: str = ""

    # Map results always have a position, like a saved Place that has one.
    has_location = True


# OpenStreetMap's own classification, mapped onto the app's few categories.
EAT_TYPES = {
    "restaurant", "cafe", "bar", "pub", "fast_food", "bakery", "ice_cream", "food_court",
    "biergarten", "confectionery", "pastry", "deli", "wine", "taverna",
}  # fmt: skip
MUSEUM_TYPES = {"museum", "gallery", "arts_centre"}
SEE_CLASSES = {"historic", "tourism", "building", "man_made", "place"}
NATURE_CLASSES = {"natural", "leisure", "waterway"}


def category_for(osm_class, osm_type):
    if osm_type in MUSEUM_TYPES:
        return Category.MUSEUM
    if osm_type in EAT_TYPES:
        return Category.EAT
    if osm_class == "shop":
        return Category.SHOP
    if osm_class in NATURE_CLASSES:
        return Category.NATURE
    if osm_class in SEE_CLASSES or osm_class == "amenity" and osm_type == "place_of_worship":
        return Category.SEE
    return Category.OTHER


def _locality(address):
    for key in ("city", "town", "village", "municipality", "suburb"):
        if address.get(key):
            return address[key]
    return ""


def _street_address(address):
    street = " ".join(filter(None, (address.get("road"), address.get("house_number"))))
    return ", ".join(filter(None, (street, address.get("postcode"))))


def _website(extratags):
    url = extratags.get("website") or extratags.get("contact:website") or ""
    return url if url.startswith(("http://", "https://")) else ""


def _wikidata(value):
    """A Wikidata id such as Q12345, or nothing if the tag holds something else."""
    value = (value or "").strip()
    return value if re.fullmatch(r"Q\d{1,12}", value) else ""


def parse(item):
    names = item.get("namedetails") or {}
    address = item.get("address") or {}
    extratags = item.get("extratags") or {}
    name = item.get("name") or names.get("name") or item.get("display_name", "").split(",")[0]
    return Found(
        osm_type=item["osm_type"],
        osm_id=int(item["osm_id"]),
        name=name,
        name_el=names.get("name:el", ""),
        name_en=names.get("name:en", ""),
        category=category_for(item.get("category", ""), item.get("type", "")),
        lat=float(item["lat"]),
        lon=float(item["lon"]),
        address=_street_address(address),
        locality=_locality(address),
        country=address.get("country", ""),
        opening_hours=extratags.get("opening_hours", "")[:500],
        website=_website(extratags)[:500],
        wikidata=_wikidata(extratags.get("wikidata", "")),
        wikipedia=extratags.get("wikipedia", "")[:300],
    )


def _wait_for_turn():
    """Space requests a second apart across all users of this server process."""
    global _last_request
    with _lock:
        delay = 1.0 - (time.monotonic() - _last_request)
        if delay > 0:
            time.sleep(delay)
        _last_request = time.monotonic()


def _fetch(params, language, endpoint="search"):
    url = f"{settings.NOMINATIM_URL}/{endpoint}?{urllib.parse.urlencode(params)}"
    # Only web addresses, so a mistyped setting can never make this read a local file.
    if not url.startswith(("https://", "http://")):
        raise SearchUnavailable("NOMINATIM_URL must be an http or https address")
    request = urllib.request.Request(  # noqa: S310 (scheme checked above)
        url,
        headers={"User-Agent": settings.NOMINATIM_USER_AGENT, "Accept-Language": language},
    )
    _wait_for_turn()
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        logger.warning("Place search failed: %s", error)
        raise SearchUnavailable from error


# How far around known coordinates to look: about a kilometre each way.
AROUND_DEGREES = 0.01


def _viewbox(around):
    if around is None:
        return {}
    lat, lon = around
    box = (lon - AROUND_DEGREES, lat + AROUND_DEGREES, lon + AROUND_DEGREES, lat - AROUND_DEGREES)
    return {"viewbox": ",".join(f"{value:.6f}" for value in box), "bounded": 1}


def _preferred(view):
    if view is None:
        return {}
    west, south, east, north = view
    return {"viewbox": f"{west:.4f},{north:.4f},{east:.4f},{south:.4f}", "bounded": 0}


def search(query, *, near="", language="en", around=None, view=None):
    """Places matching the text, best matches first. `near` names a city to look in; `around`,
    a (lat, lon) pair, keeps results close to a spot already known; `view`, the map's
    (west, south, east, north), puts what's on screen first without leaving out the rest."""
    text = ", ".join(part.strip() for part in (query, near) if part.strip())
    if not text:
        return []
    # Hashed, because typed text can hold spaces and symbols that some caches refuse in keys.
    digest = hashlib.sha256(f"{language}:{text.lower()}:{around}:{view}".encode()).hexdigest()
    key = f"osm-search:{digest}"
    cached = cache.get(key)
    if cached is None:
        cached = _fetch(
            {
                "q": text,
                "format": "jsonv2",
                "addressdetails": 1,
                "extratags": 1,
                "namedetails": 1,
                "limit": RESULT_LIMIT,
                **_viewbox(around),
                **_preferred(view),
            },
            language,
        )
        cache.set(key, cached, CACHE_SECONDS)
    results = []
    for item in cached:
        try:
            results.append(parse(item))
        except KeyError, TypeError, ValueError:
            logger.warning("Skipped a search result that couldn't be read")
    return results


def _reverse_raw(lat, lon, language):
    lat, lon = round(float(lat), 5), round(float(lon), 5)
    key = f"osm-reverse:{language}:{lat}:{lon}"
    cached = cache.get(key)
    if cached is None:
        cached = _fetch(
            {
                "lat": lat,
                "lon": lon,
                "format": "jsonv2",
                "zoom": 18,
                "addressdetails": 1,
                "extratags": 1,
                "namedetails": 1,
            },
            language,
            endpoint="reverse",
        )
        cache.set(key, cached, CACHE_SECONDS)
    return cached if isinstance(cached, dict) and not cached.get("error") else {}


def reverse(lat, lon, *, language="en"):
    """The named place at a spot on the map, such as the café a finger is held on, or None when
    the spot is only a street or a building with no name. Raises SearchUnavailable."""
    item = _reverse_raw(lat, lon, language)
    if not item.get("name"):
        return None
    try:
        return parse(item)
    except KeyError, TypeError, ValueError:
        return None


def address_at(lat, lon, *, language="en"):
    """(street address, city, country) at a spot, or blanks when the map can't say."""
    try:
        address = _reverse_raw(lat, lon, language).get("address") or {}
    except SearchUnavailable:
        address = {}
    return _street_address(address), _locality(address), address.get("country", "")


def city_wikidata(lat, lon):
    """The Wikidata id of the city or town around a spot, such as Q31487 for Kraków."""
    lat, lon = round(float(lat), 2), round(float(lon), 2)
    key = f"osm-city:{lat}:{lon}"
    cached = cache.get(key)
    if cached is None:
        data = _fetch(
            {"lat": lat, "lon": lon, "format": "jsonv2", "zoom": 10, "extratags": 1},
            "en",
            endpoint="reverse",
        )
        cached = _wikidata(((data or {}).get("extratags") or {}).get("wikidata", ""))
        cache.set(key, cached, CACHE_SECONDS)
    return cached
