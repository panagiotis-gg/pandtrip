"""Photos and descriptions for places, from Wikidata, Wikipedia and Wikimedia Commons.

OpenStreetMap links many sights to Wikidata (a "wikidata" tag such as Q131013). From there come a
photo (Commons, property P18) and the place's Wikipedia articles, whose summaries become the
description in Greek or English. Cafés and shops rarely have any of this; they get a category icon.

Everything here is free and openly licensed. Photos are shown from Wikimedia's servers with a link
to their Commons page for the credit; descriptions link to their Wikipedia article. Wikimedia asks
for an identifying User-Agent, which WIKIMEDIA_USER_AGENT gives.
"""

import dataclasses
import hashlib
import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.core.cache import cache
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
    fill_names([place])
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


# Names change rarely, and a search shows the same places again and again.
LABEL_CACHE_SECONDS = 30 * 24 * 60 * 60
LABEL_BATCH = 50


def _fetch_labels(qids):
    """Wikidata's Greek and English names for up to 50 items, as its API returns them."""
    return _get_json(
        "https://www.wikidata.org/w/api.php?"
        + urllib.parse.urlencode(
            {
                "action": "wbgetentities",
                "ids": "|".join(qids),
                "props": "labels",
                "languages": "|".join(LANGUAGES),
                "format": "json",
            }
        )
    )


def labels(qids):
    """The Greek and English names Wikidata has for items: {qid: {"el": ..., "en": ...}}.
    OpenStreetMap often has only the local name, such as Polish, while Wikidata has the others.
    Without Wikidata the answer is simply shorter: names are a nicety, never a reason to fail."""
    names, missing = {}, []
    for qid in dict.fromkeys(qids):
        if not qid:
            continue
        kept = cache.get(f"wikidata-labels:{qid}")
        if kept is None:
            missing.append(qid)
        else:
            names[qid] = kept
    for start in range(0, len(missing), LABEL_BATCH):
        chunk = missing[start : start + LABEL_BATCH]
        try:
            data = _fetch_labels(chunk) or {}
        except Unavailable:
            logger.warning("Couldn't look up names on Wikidata")
            break
        entities = data.get("entities") or {}
        for qid in chunk:
            if qid not in entities:
                continue
            found = entities[qid].get("labels") or {}
            names[qid] = {
                lang: ((found.get(lang) or {}).get("value") or "")[:200] for lang in LANGUAGES
            }
            cache.set(f"wikidata-labels:{qid}", names[qid], LABEL_CACHE_SECONDS)
    return names


def with_names(results):
    """Map results with Greek and English names filled in from Wikidata where the map has none."""
    wanted = [
        found.wikidata
        for found in results
        if found.wikidata and not (found.name_el and found.name_en)
    ]
    if not wanted:
        return results
    names = labels(wanted)
    return [
        dataclasses.replace(
            found,
            name_el=found.name_el or names[found.wikidata]["el"],
            name_en=found.name_en or names[found.wikidata]["en"],
        )
        if found.wikidata in names
        else found
        for found in results
    ]


def fill_names(places):
    """Give saved places the Greek and English names Wikidata has, where they have none. Returns
    how many changed."""
    places = [place for place in places if place.wikidata and not (place.name_el and place.name_en)]
    names = labels([place.wikidata for place in places])
    changed = 0
    for place in places:
        found = names.get(place.wikidata)
        if not found:
            continue
        name_el, name_en = place.name_el or found["el"], place.name_en or found["en"]
        if (name_el, name_en) != (place.name_el, place.name_en):
            place.name_el, place.name_en = name_el, name_en
            place.save(update_fields=["name_el", "name_en", "search_key"])
            changed += 1
    return changed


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
