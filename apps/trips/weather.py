"""Where to ask the weather for, for each day of a trip. The phone asks Open-Meteo itself (free, no
key) and keeps the answer for a few hours, so this only says where each day happens."""

from django.utils.translation import gettext as _

from apps.places.models import Category

# Rounded to about a kilometre: enough for the weather, and it says less about where anyone is.
PRECISION = 2


def _rounded(lat, lon):
    return {"lat": round(lat, PRECISION), "lon": round(lon, PRECISION)}


def day_spot(cities, stops, items):
    """Where one day happens: its first planned place with coordinates, else where the group
    stays, else the city's name for the phone to look up. With whether any stop is outdoors."""
    planned = [item for item in items if item.status != item.Status.SKIPPED]
    spot = {"place": ""}
    for item in planned:
        if item.place is not None and item.place.lat is not None:
            spot.update(_rounded(item.place.lat, item.place.lon))
            break
    else:
        for stop in stops:
            if stop.city in cities and stop.has_stay:
                spot.update(_rounded(stop.stay_lat, stop.stay_lon))
                break
    if cities:
        city = cities[-1]
        spot["place"] = ", ".join(filter(None, (city.name_en or city.name_el, city.country)))
    spot["outdoor"] = any(
        item.place is not None and item.place.category == Category.NATURE for item in planned
    )
    return spot


def text():
    """What the weather line says, in the current language."""
    return {
        "clear": _("Sunny"),
        "partly": _("Partly cloudy"),
        "cloudy": _("Cloudy"),
        "fog": _("Fog"),
        "drizzle": _("Drizzle"),
        "rain": _("Rain"),
        "snow": _("Snow"),
        "showers": _("Showers"),
        "storm": _("Thunderstorms"),
        "rain_chance": _("%(chance)s%% chance of rain"),
        "outdoor_rain": _("Rain likely on a day with outdoor stops. Have an indoor plan ready."),
        "weather": _("Weather"),
    }
