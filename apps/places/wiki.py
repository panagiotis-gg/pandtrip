"""Photos and descriptions for places, from Wikidata, Wikipedia and Wikimedia Commons.

OpenStreetMap links many sights to Wikidata (a "wikidata" tag such as Q131013). From there come a
photo (Commons, property P18) and the place's Wikipedia articles, whose summaries become the
description in Greek or English. Cafés and shops rarely have any of this; they get a category icon.

Everything here is free and openly licensed. Photos are shown from Wikimedia's servers with a link
to their Commons page for the credit; descriptions link to their Wikipedia article. Wikimedia asks
for an identifying User-Agent, which WIKIMEDIA_USER_AGENT gives.
"""

import hashlib
import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.utils import timezone

from . import osm
from .models import Place

logger = logging.getLogger(__name__)

LANGUAGES = ("el", "en")
# Wikimedia serves thumbnails only in its standard widths (such as 120, 250, 330, 500 and 960);
# others are refused.
THUMB_WIDTH = 500
SMALL_WIDTH = 250
TIMEOUT = 6
DESCRIPTION_LIMIT = 2000


class Unavailable(Exception):
    pass


def _get_json(url):
    if not url.startswith("https://"):
        raise Unavailable(url)
    request = urllib.request.Request(  # noqa: S310 (https checked above)
        url, headers={"User-Agent": settings.WIKIMEDIA_USER_AGENT, "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise Unavailable(url) from error
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise Unavailable(url) from error


def commons_thumb(file_name, width=THUMB_WIDTH):
    """A resized copy of a Commons file, by the address Wikimedia's servers use for it."""
    name = file_name.strip().replace(" ", "_")
    digest = hashlib.md5(name.encode()).hexdigest()  # noqa: S324 (Commons' path scheme, not security)
    quoted = urllib.parse.quote(name)
    return (
        f"https://upload.wikimedia.org/wikipedia/commons/thumb/{digest[0]}/{digest[:2]}/"
        f"{quoted}/{width}px-{quoted}"
    )


def commons_page(file_name):
    return "https://commons.wikimedia.org/wiki/File:" + urllib.parse.quote(
        file_name.strip().replace(" ", "_")
    )


def osm_tags(place):
    """The Wikidata and Wikipedia tags OpenStreetMap has for a place saved before they were kept."""
    letter = {"node": "N", "way": "W", "relation": "R"}.get(place.osm_type)
    if not letter or not place.osm_id:
        return "", ""
    url = f"{settings.NOMINATIM_URL}/lookup?" + urllib.parse.urlencode(
        {"osm_ids": f"{letter}{place.osm_id}", "format": "jsonv2", "extratags": 1}
    )
    if not url.startswith(("https://", "http://")):
        return "", ""
    request = urllib.request.Request(  # noqa: S310 (scheme checked above)
        url, headers={"User-Agent": settings.NOMINATIM_USER_AGENT}
    )
    osm._wait_for_turn()
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
            results = json.load(response)
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise Unavailable(url) from error
    if not results:
        return "", ""
    tags = results[0].get("extratags") or {}
    return osm._wikidata(tags.get("wikidata", "")), (tags.get("wikipedia") or "")[:300]


def entity(qid):
    """The photo file and Wikipedia article titles Wikidata has for an item."""
    data = _get_json(f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json")
    item = ((data or {}).get("entities") or {}).get(qid) or {}
    image = ""
    for claim in (item.get("claims") or {}).get("P18", []):
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(value, str) and value:
            image = value
            break
    titles = {}
    for lang in LANGUAGES:
        title = ((item.get("sitelinks") or {}).get(f"{lang}wiki") or {}).get("title")
        if title:
            titles[lang] = title
    return image, titles


def summary(lang, title):
    """The opening of a Wikipedia article, as plain text, with its address and photo."""
    quoted = urllib.parse.quote(title.replace(" ", "_"), safe="")
    data = _get_json(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quoted}")
    if not data or data.get("type") == "disambiguation" or not data.get("extract"):
        return None
    url = (((data.get("content_urls") or {}).get("mobile") or {}).get("page")) or ""
    thumb = (data.get("thumbnail") or {}).get("source") or ""
    return {
        "text": data["extract"][:DESCRIPTION_LIMIT],
        "url": url if url.startswith("https://") else "",
        "title": data.get("title") or title,
        "thumb": thumb if thumb.startswith("https://upload.wikimedia.org/") else "",
    }


def _titles_from_tag(tag):
    """The "el:Ακρόπολη Αθηνών" form OpenStreetMap uses for a single Wikipedia article."""
    lang, _sep, title = (tag or "").partition(":")
    return {lang: title} if lang in LANGUAGES and title else {}


def enrich(place, *, force=False):
    """Look up a place's photo and descriptions once, and keep them. Returns True if anything was
    found. A failed lookup leaves the place to be tried again later."""
    if place.info_checked_at and not force:
        return bool(place.image_url or place.descriptions)
    try:
        if place.source == Place.Source.OSM and not (place.wikidata or place.wikipedia):
            place.wikidata, place.wikipedia = osm_tags(place)
        image, titles = ("", {})
        if place.wikidata:
            image, titles = entity(place.wikidata)
        titles = titles or _titles_from_tag(place.wikipedia)
        descriptions = {}
        for lang, title in titles.items():
            found = summary(lang, title)
            if found:
                descriptions[lang] = found
    except Unavailable:
        logger.warning("Couldn't look up details for place %s", place.pk)
        return False
    place.descriptions = {
        lang: {key: entry[key] for key in ("text", "url", "title")}
        for lang, entry in descriptions.items()
    }
    if image:
        place.image_url = commons_thumb(image)
        place.image_credit_url = commons_page(image)
    else:
        thumb = next((entry["thumb"] for entry in descriptions.values() if entry["thumb"]), "")
        place.image_url = thumb
        place.image_credit_url = next(
            (entry["url"] for entry in descriptions.values() if entry["thumb"]), ""
        )
    place.info_checked_at = timezone.now()
    place.save(
        update_fields=[
            "wikidata",
            "wikipedia",
            "descriptions",
            "image_url",
            "image_credit_url",
            "info_checked_at",
        ]
    )
    return bool(place.image_url or place.descriptions)


def images_for(qids):
    """Photos for several Wikidata items in one request: {qid: thumbnail address}."""
    qids = [qid for qid in dict.fromkeys(qids) if qid][:50]
    if not qids:
        return {}
    data = _get_json(
        "https://www.wikidata.org/w/api.php?"
        + urllib.parse.urlencode(
            {"action": "wbgetentities", "ids": "|".join(qids), "props": "claims", "format": "json"}
        )
    )
    images = {}
    for qid, item in ((data or {}).get("entities") or {}).items():
        for claim in (item.get("claims") or {}).get("P18", []):
            value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(value, str) and value:
                images[qid] = commons_thumb(value, width=SMALL_WIDTH)
                break
    return images
