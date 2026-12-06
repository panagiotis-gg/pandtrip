"""Notable sights near a saved place, from Wikipedia's search by location.

Open data has no star ratings, so "worth seeing" here means notable enough to have a Wikipedia
article. One request to Wikipedia returns the articles about places within walking distance, each
with a photo, a one-line description and its Wikidata id. The person's language is asked first,
and English fills in when it has few. Answers are cached for a week.

(OpenStreetMap's Overpass service was tried first, but its free public servers were too often busy
or down to rely on.)
"""

import hashlib
import json
import logging
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache

from apps.core.geo import distance_metres

logger = logging.getLogger(__name__)

RADIUS_METRES = 800
# An article this long (in bytes) usually means a major sight; those come before small ones.
MAJOR_ARTICLE = 15000
SHOWN = 6
ENOUGH = 4
CACHE_SECONDS = 7 * 24 * 3600
THUMB_HOSTS = ("https://upload.wikimedia.org/", "https://thumb.wikimedia.org/")
# Wikipedia's search by location returns everything with coordinates: districts, stations,
# schools, even events. Only articles whose title or description names something to see are kept.
# Compared without accents and in lower case, as word beginnings ("museu" catches "museum").
SIGHT_WORDS = (
    # English
    "museum", "museu", "gallery", "cathedral", "church", "chapel", "basilica", "abbey",
    "monastery", "temple", "mosque", "synagogue", "monument", "memorial", "statue", "sculpture",
    "palace", "castle", "fortress", "fort", "tower", "bridge", "park", "garden", "square",
    "fountain", "theatre", "theater", "opera", "market", "ruins", "archaeological", "ancient",
    "landmark", "viewpoint", "lighthouse", "aqueduct", "gate", "arch", "mansion", "library",
    "zoo", "aquarium", "beach", "stadium", "hall",
    # Greek
    "μουσει", "πινακοθηκ", "καθεδρικ", "εκκλησι", "ναος", "ναου", "παρεκκλησι", "μονη", "μοναστηρ",
    "τζαμι", "συναγωγ", "μνημει", "αγαλμα", "γλυπτ", "ανακτορ", "παλατ", "καστρ", "φρουρι",
    "πυργ", "γεφυρ", "παρκο", "κηπο", "πλατει", "κρην", "θεατρ", "οπερα", "αγορα", "ερειπι",
    "αρχαιολογικ", "αρχαι", "φαρο", "υδραγωγει", "πυλη", "αψιδα", "μεγαρο", "βιβλιοθηκ",
    "ζωολογικ", "ενυδρει", "παραλι", "σταδιο", "στοα", "τειχ",
)  # fmt: skip
NOT_SIGHTS = (
    "station", "σταθμος", "school", "σχολει", "university", "πανεπιστημι", "diocese",
    "μητροπολη", "title", "death", "funeral", "company", "εταιρει", "district", "περιφερει",
    "περιοχη", "municipality", "δημος", "neighbourhood", "neighborhood", "συνοικι", "borough",
    "county", "κομητει",
)  # fmt: skip


def _plain(text):
    decomposed = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def is_sight(title, description):
    """Whether a Wikipedia article is about something to go and see."""
    description, title = _plain(description), _plain(title)
    if any(word in description for word in NOT_SIGHTS):
        return False
    words = re.findall(r"\w+", f"{title} {description}")
    return any(word.startswith(SIGHT_WORDS) for word in words)


class Unavailable(Exception):
    pass


@dataclass(frozen=True)
class Sight:
    wikidata: str
    title: str
    lang: str
    description: str
    lat: float
    lon: float
    thumb: str
    metres: int
    major: bool = False

    @property
    def url(self):
        return f"https://{self.lang}.wikipedia.org/wiki/" + urllib.parse.quote(
            self.title.replace(" ", "_")
        )


def _ask(lang, lat, lon):
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "generator": "geosearch",
        "ggscoord": f"{lat:.5f}|{lon:.5f}",
        "ggsradius": RADIUS_METRES,
        "ggslimit": 20,
        "prop": "pageimages|description|coordinates|pageprops|info",
        "piprop": "thumbnail",
        "pithumbsize": 250,
        "ppprop": "wikibase_item",
        "colimit": 20,
    }
    key = "wikigeo:" + hashlib.sha256(f"{lang}:{lat:.5f}:{lon:.5f}".encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(  # noqa: S310 (a fixed https address)
        url, headers={"User-Agent": settings.WIKIMEDIA_USER_AGENT}
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            pages = json.load(response).get("query", {}).get("pages", [])
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        logger.warning("Nearby sights lookup failed: %s", error)
        raise Unavailable(url) from error
    cache.set(key, pages, CACHE_SECONDS)
    return pages


def _sight(page, lang, lat, lon):
    coordinates = (page.get("coordinates") or [{}])[0]
    qid = (page.get("pageprops") or {}).get("wikibase_item", "")
    if "lat" not in coordinates or not qid or not page.get("title"):
        return None
    description = page.get("description") or ""
    if not is_sight(page["title"], description):
        return None
    thumb = (page.get("thumbnail") or {}).get("source", "")
    return Sight(
        wikidata=qid,
        title=page["title"][:200],
        lang=lang,
        description=description[:200],
        lat=float(coordinates["lat"]),
        lon=float(coordinates["lon"]),
        thumb=thumb if thumb.startswith(THUMB_HOSTS) else "",
        metres=round(distance_metres(lat, lon, coordinates["lat"], coordinates["lon"])),
        major=(page.get("length") or 0) >= MAJOR_ARTICLE,
    )


def around(place, language="el"):
    """Notable sights near a place with a pin: major ones (long articles) first, then the closest,
    in the person's language first."""
    if not place.has_location:
        return []
    found = {}
    for lang in dict.fromkeys((language, "en")):
        for page in _ask(lang, place.lat, place.lon):
            sight = _sight(page, lang, place.lat, place.lon)
            if sight and sight.wikidata not in found and sight.wikidata != place.wikidata:
                found[sight.wikidata] = sight
        if len(found) >= ENOUGH:
            break
    # The place itself, when it has no Wikidata link of its own to recognise it by.
    sights = [s for s in found.values() if not (s.metres < 30 and s.title == place.name)]
    return sorted(sights, key=lambda s: (not s.major, s.metres))[:SHOWN]


def find(place, wikidata, language="el"):
    """One of the sights shown, again from the cache, so saving uses what Wikipedia said."""
    return next((s for s in around(place, language) if s.wikidata == wikidata), None)
