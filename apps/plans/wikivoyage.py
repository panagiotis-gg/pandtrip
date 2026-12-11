"""What to see, do, eat and drink in a city, from English Wikivoyage.

Wikivoyage's city guides keep their recommendations as listings: a name, a position, an address,
opening hours, a price and a short text, under See, Do, Eat and Drink. Eat and Drink are split
into Budget, Mid-range and Splurge, and the budget places are often where locals go. Big cities
have a guide per district ("Kraków/Kazimierz"), each with its own listings.

The city's guide is found from a spot in it: OpenStreetMap names the city there and links it to
Wikidata, which knows the guide's title. That works whatever language and spelling the trip uses
for the city. Everything is cached for a week, and is free and openly licensed (CC BY-SA).
"""

import logging
import re
import urllib.parse
from dataclasses import dataclass

from django.core.cache import cache

from apps.core.geo import distance_metres
from apps.places import osm, wiki

logger = logging.getLogger(__name__)

API = "https://en.wikivoyage.org/w/api.php"
CACHE_SECONDS = 7 * 24 * 3600
KINDS = ("see", "do", "eat", "drink")
TIERS = {"budget": "budget", "mid-range": "mid", "midrange": "mid", "splurge": "splurge"}
# Wikivoyage answers at most 50 pages' text in one request.
PAGES_AT_ONCE = 50


class Unavailable(Exception):
    pass


@dataclass(frozen=True)
class Listing:
    kind: str
    name: str
    lat: float
    lon: float
    address: str = ""
    content: str = ""
    price: str = ""
    hours: str = ""
    url: str = ""
    wikidata: str = ""
    district: str = ""
    tier: str = ""
    lastedit: str = ""

    @property
    def key(self):
        return f"{self.kind}:{self.name.lower()}"


def _get(params):
    try:
        return wiki._get_json(f"{API}?{urllib.parse.urlencode({**params, 'format': 'json'})}")
    except wiki.Unavailable as error:
        raise Unavailable from error


def title_for(qid):
    """The English Wikivoyage guide Wikidata links to an item, such as "Kraków" for Q31487."""
    try:
        data = wiki._get_json(
            "https://www.wikidata.org/w/api.php?"
            + urllib.parse.urlencode(
                {
                    "action": "wbgetentities",
                    "ids": qid,
                    "props": "sitelinks",
                    "sitefilter": "enwikivoyage",
                    "format": "json",
                }
            )
        )
    except wiki.Unavailable as error:
        raise Unavailable from error
    item = ((data or {}).get("entities") or {}).get(qid) or {}
    return ((item.get("sitelinks") or {}).get("enwikivoyage") or {}).get("title", "")


def title_by_name(name):
    """The guide with the city's own name, such as "Lisbon", when the map's area around a spot
    is only a district without one. "" when there's no such guide."""
    if not name:
        return ""
    data = _get({"action": "query", "titles": name, "redirects": 1})
    pages = ((data or {}).get("query") or {}).get("pages") or {}
    page = next(iter(pages.values()), {})
    if "missing" in page or "invalid" in page:
        return ""
    return page.get("title", "")


# A Wikipedia article with the listing's name only counts if it's about something this close.
SAME_PLACE_METRES = 3000


def wikidata_by_name(found):
    """Wikidata ids for listings that don't give one, from English Wikipedia articles with the same
    name about a spot close by: {listing key: qid}. Most listings carry no id, including famous
    ones, and the id is how fame is measured."""
    wanted = [listing for listing in found if not listing.wikidata]
    ids = {}
    for start in range(0, len(wanted), PAGES_AT_ONCE):
        chunk = wanted[start : start + PAGES_AT_ONCE]
        key = "wikipedia-ids:" + "|".join(sorted(listing.key for listing in chunk))
        answer = cache.get(key)
        if answer is None:
            try:
                answer = (
                    wiki._get_json(
                        "https://en.wikipedia.org/w/api.php?"
                        + urllib.parse.urlencode(
                            {
                                "action": "query",
                                "titles": "|".join(listing.name for listing in chunk),
                                "redirects": 1,
                                "prop": "pageprops|coordinates",
                                "ppprop": "wikibase_item|disambiguation",
                                "format": "json",
                                "formatversion": 2,
                            }
                        )
                    )
                    or {}
                )
            except wiki.Unavailable:
                logger.warning("Couldn't match listings to Wikipedia")
                break
            cache.set(key, answer, CACHE_SECONDS)
        query = answer.get("query") or {}
        renamed = {}
        for step in (query.get("normalized") or []) + (query.get("redirects") or []):
            renamed[step["from"]] = step["to"]
        pages = {page.get("title"): page for page in query.get("pages") or []}
        for listing in chunk:
            title = listing.name
            for _hop in range(3):
                title = renamed.get(title, title)
            page = pages.get(title) or {}
            props = page.get("pageprops") or {}
            spots = page.get("coordinates") or []
            if "disambiguation" in props or not props.get("wikibase_item") or not spots:
                continue
            near = distance_metres(listing.lat, listing.lon, spots[0]["lat"], spots[0]["lon"])
            if near <= SAME_PLACE_METRES:
                ids[listing.key] = props["wikibase_item"]
    return ids


def fame(qids):
    """How many Wikipedias have an article about each item: {qid: count}. A sight in dozens of
    languages is one of the city's highlights; one in two or three is a local curiosity."""
    counts, missing = {}, []
    for qid in dict.fromkeys(qids):
        kept = cache.get(f"wikidata-fame:{qid}")
        if kept is None:
            missing.append(qid)
        else:
            counts[qid] = kept
    for start in range(0, len(missing), PAGES_AT_ONCE):
        chunk = missing[start : start + PAGES_AT_ONCE]
        try:
            data = wiki._get_json(
                "https://www.wikidata.org/w/api.php?"
                + urllib.parse.urlencode(
                    {
                        "action": "wbgetentities",
                        "ids": "|".join(chunk),
                        "props": "sitelinks",
                        "format": "json",
                    }
                )
            )
        except wiki.Unavailable:
            logger.warning("Couldn't ask Wikidata how well known the sights are")
            break
        entities = (data or {}).get("entities") or {}
        for qid in chunk:
            if qid in entities:
                links = entities[qid].get("sitelinks") or {}
                counts[qid] = sum(
                    1 for site in links if site.endswith("wiki") and site != "commonswiki"
                )
                cache.set(f"wikidata-fame:{qid}", counts[qid], CACHE_SECONDS)
    return counts


def city_title(lat, lon):
    """The Wikivoyage guide for the city around a spot, or "" when there isn't one."""
    key = f"wikivoyage-city:{round(lat, 2)}:{round(lon, 2)}"
    title = cache.get(key)
    if title is None:
        try:
            qid = osm.city_wikidata(lat, lon)
        except osm.SearchUnavailable as error:
            raise Unavailable from error
        title = title_for(qid) if qid else ""
        cache.set(key, title, CACHE_SECONDS)
    return title


def _district_pages(title):
    data = _get(
        {
            "action": "query",
            "list": "allpages",
            "apprefix": f"{title}/",
            "apnamespace": 0,
            "apfilterredir": "nonredirects",
            "aplimit": PAGES_AT_ONCE - 1,
        }
    )
    return [page["title"] for page in ((data or {}).get("query") or {}).get("allpages", [])]


def _texts(titles):
    data = _get(
        {
            "action": "query",
            "prop": "revisions",
            "rvprop": "content",
            "rvslots": "main",
            "titles": "|".join(titles),
            "formatversion": 2,
        }
    )
    texts = {}
    for page in ((data or {}).get("query") or {}).get("pages", []):
        revisions = page.get("revisions") or []
        if revisions:
            texts[page["title"]] = ((revisions[0].get("slots") or {}).get("main") or {}).get(
                "content", ""
            )
    return texts


def listings(title):
    """Every listing with a position in a city's guide and its district guides."""
    key = f"wikivoyage-listings:{title}"
    found = cache.get(key)
    if found is None:
        titles = [title, *_district_pages(title)][:PAGES_AT_ONCE]
        found = []
        for page, text in _texts(titles).items():
            district = page.split("/", 1)[1] if "/" in page else ""
            found.extend(parse(text, district=district))
        cache.set(key, found, CACHE_SECONDS)
    return found


# Reading the wiki text

HEADING = re.compile(r"^(={2,4})\s*(.*?)\s*\1\s*$", re.MULTILINE)
TEMPLATE_START = re.compile(r"\{\{\s*(see|do|eat|drink|listing)\s*[|\n}]", re.IGNORECASE)


def _template_end(text, start):
    depth = 0
    index = start
    while index < len(text) - 1:
        pair = text[index : index + 2]
        if pair == "{{":
            depth += 1
            index += 2
        elif pair == "}}":
            depth -= 1
            index += 2
            if depth == 0:
                return index
        else:
            index += 1
    return len(text)


def _fields(body):
    """The template's name=value pairs, split on the bars that aren't inside a link or template."""
    parts, depth, current = [], 0, []
    for index, char in enumerate(body):
        pair = body[index : index + 2]
        if pair in ("{{", "[["):
            depth += 1
        elif pair in ("}}", "]]"):
            depth -= 1
        if char == "|" and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    fields = {}
    for part in parts[1:]:
        name, sep, value = part.partition("=")
        if sep:
            fields[name.strip().lower()] = value.strip()
    return fields


def plain(text):
    """Wiki text as plain words: links become their text, formatting and notes go."""
    text = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>|<!--.*?-->", "", text, flags=re.DOTALL)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[https?://\S+\s+([^\]]*)\]", r"\1", text)
    text = re.sub(r"\[https?://\S+\]", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("'''", "").replace("''", "")
    return re.sub(r"\s+", " ", text).strip()


def _number(value):
    try:
        return float(value)
    except ValueError:
        return None


def _section_for(headings, position):
    """The level-2 section (Eat, Drink…) and the level-3 heading under it at a position."""
    section = tier = ""
    for match in headings:
        if match.start() > position:
            break
        level, title = len(match.group(1)), plain(match.group(2)).lower()
        if level == 2:
            section, tier = title, ""
        elif level == 3:
            tier = title
    return section, tier


def parse(text, *, district=""):
    headings = list(HEADING.finditer(text))
    found = []
    for match in TEMPLATE_START.finditer(text):
        end = _template_end(text, match.start())
        fields = _fields(text[match.start() + 2 : end - 2])
        kind = match.group(1).lower()
        if kind == "listing":
            kind = fields.get("type", "").lower()
        if kind not in KINDS:
            continue
        name = plain(fields.get("name", ""))
        lat, lon = _number(fields.get("lat", "")), _number(fields.get("long", ""))
        if not name or lat is None or lon is None:
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        _section, heading = _section_for(headings, match.start())
        url = fields.get("url", "")
        wikidata = fields.get("wikidata", "").upper()
        found.append(
            Listing(
                kind=kind,
                name=name[:200],
                lat=lat,
                lon=lon,
                address=plain(fields.get("address", ""))[:300],
                content=plain(fields.get("content", "") or fields.get("description", ""))[:600],
                price=plain(fields.get("price", ""))[:200],
                hours=plain(fields.get("hours", ""))[:200],
                url=url if url.startswith(("https://", "http://")) else "",
                wikidata=wikidata if re.fullmatch(r"Q\d+", wikidata) else "",
                district=district,
                tier=TIERS.get(heading, ""),
                lastedit=fields.get("lastedit", "")[:10],
            )
        )
    return found
