"""Reads Google Takeout exports of saved places.

Google offers no way for an app to read saved lists, so people download them from
takeout.google.com and upload the file here. Two parts of Takeout hold them:

- "Saved": one CSV file per list, with columns such as Title, Note, URL, Tags and Comment,
  headed in the account's language.
  Rows rarely carry coordinates, except dropped pins, whose URL holds them.
- "Maps (your places)": "Saved Places.json", GeoJSON of starred places, with coordinates and
  usually an address. Both the folder and the file are named in the account's language.

Google has changed both formats before, so everything here is read loosely: column names in any
case, several known spellings of each field, and rows that can't be read are counted, not fatal.
This module knows nothing about the database; it only turns files into rows.
"""

import csv
import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import parse_qs, unquote, urlparse

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ENTRY_BYTES = 5 * 1024 * 1024
MAX_ROWS = 2000

# Places with coordinates of exactly 0,0 are Google's way of saying "unknown".
NULL_ISLAND = (0.0, 0.0)


class TakeoutError(Exception):
    pass


@dataclass(frozen=True)
class Row:
    list_name: str
    name: str
    note: str
    url: str
    address: str = ""
    lat: float | None = None
    lon: float | None = None

    @property
    def key(self):
        """Stays the same when the same place is exported again, so re-imports skip it."""
        identity = normalize_url(self.url) or f"{self.name.lower()}|{self.lat}|{self.lon}"
        return hashlib.sha256(identity.encode()).hexdigest()[:40]


@dataclass(frozen=True)
class Reading:
    rows: list
    unreadable: int


COORDINATE_PATTERNS = (
    re.compile(r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)"),
    re.compile(r"@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)"),
    re.compile(r"/search/(-?\d+(?:\.\d+)?),\s*\+?(-?\d+(?:\.\d+)?)"),
)


def _valid(lat, lon):
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat, lon) == NULL_ISLAND:
        return None
    return lat, lon


def coordinates_from_url(url):
    """Coordinates written into a Google Maps link, when it has them."""
    if not url:
        return None
    text = unquote(url)
    for pattern in COORDINATE_PATTERNS:
        if match := pattern.search(text):
            return _valid(float(match.group(1)), float(match.group(2)))
    query = parse_qs(urlparse(text).query)
    for value in query.get("q", []) + query.get("query", []):
        if match := re.fullmatch(r"\s*(-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)\s*", value):
            return _valid(float(match.group(1)), float(match.group(2)))
    return None


def normalize_url(url):
    """The part of a Google Maps link that names the place, without tracking and view details."""
    if not url:
        return ""
    parsed = urlparse(url.strip())
    query = parse_qs(parsed.query)
    for key in ("cid", "ftid", "q", "query_place_id"):
        if query.get(key):
            return f"{parsed.netloc}{parsed.path}?{key}={query[key][0]}".lower()
    path = re.sub(r"/@[^/]*", "", parsed.path)
    return f"{parsed.netloc}{path}".lower().rstrip("/")


def _pick(record, *names):
    lowered = {str(key).strip().lower(): value for key, value in record.items()}
    for name in names:
        value = lowered.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


# Takeout writes the column headings in the account's language. These are the known ones; others
# fall back to Google's fixed order: title, note, URL, tags, comment.
COLUMN_NAMES = {
    "title": {"title", "name", "τίτλος", "titel", "titre", "título", "titolo"},
    "note": {"note", "σημείωση", "notiz", "nota", "notitie"},
    "comment": {"comment", "σχόλιο", "kommentar", "commentaire", "comentario", "commento"},
    "url": {"url"},
}
GOOGLE_ORDER = {"title": 0, "note": 1, "url": 2, "comment": 4}


class NotAList(Exception):
    """A CSV that isn't a Google Maps list, such as one from another part of Takeout."""


def _columns(header):
    """Which column holds what, by heading in any known language, else by Google's order."""
    headings = [heading.strip().lower() for heading in header]
    found = {}
    for field, names in COLUMN_NAMES.items():
        for index, heading in enumerate(headings):
            if heading in names:
                found[field] = index
                break
    if "url" not in found:
        raise NotAList
    if found["url"] == GOOGLE_ORDER["url"]:
        for field, index in GOOGLE_ORDER.items():
            if index < len(headings):
                found.setdefault(field, index)
    return found


def read_list_csv(text, list_name):
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header:
        return [], 0
    columns = _columns(header)

    def cell(record, field):
        index = columns.get(field)
        if index is None or index >= len(record):
            return ""
        return record[index].strip()

    rows, unreadable = [], 0
    for record in reader:
        if not any(value.strip() for value in record):
            continue
        url = cell(record, "url")
        name = cell(record, "title")
        note = " ".join(filter(None, (cell(record, "note"), cell(record, "comment"))))
        coordinates = coordinates_from_url(url)
        if not name and not coordinates:
            unreadable += 1
            continue
        rows.append(
            Row(
                list_name=list_name,
                name=name,
                note=note,
                url=url,
                lat=coordinates[0] if coordinates else None,
                lon=coordinates[1] if coordinates else None,
            )
        )
    return rows, unreadable


# What Google writes in place of a comment when it lost a starred place's details. It isn't the
# person's note, so it isn't kept as one.
GOOGLE_NOTICES = {
    "no location information is available for this saved place",
    "δεν υπάρχουν διαθέσιμες πληροφορίες τοποθεσίας γι' αυτό το αποθηκευμένο μέρος",
}


def _feature_coordinates(feature, location):
    geo = location.get("Geo Coordinates") or {}
    try:
        if geo:
            return _valid(float(geo["Latitude"]), float(geo["Longitude"]))
        lon, lat = (feature.get("geometry") or {}).get("coordinates")[:2]
        return _valid(float(lat), float(lon))
    except KeyError, TypeError, ValueError:
        return None


def _searched_text(url):
    """The words in a link like maps.google.com/?q=Some+Place, when they aren't coordinates."""
    for value in parse_qs(urlparse(url or "").query).get("q", []):
        value = value.strip()
        if value and not re.fullmatch(r"-?\d+(?:\.\d+)?,\s*-?\d+(?:\.\d+)?", value):
            return value[:200]
    return ""


def read_saved_places_json(text, list_name):
    try:
        data = json.loads(text)
    except ValueError as error:
        raise TakeoutError("not-json") from error
    features = data.get("features") if isinstance(data, dict) else None
    if not isinstance(features, list):
        raise TakeoutError("not-geojson")
    rows, unreadable = [], 0
    for feature in features:
        if not isinstance(feature, dict):
            unreadable += 1
            continue
        properties = feature.get("properties") or {}
        location = properties.get("location") or properties.get("Location") or {}
        url = _pick(properties, "google_maps_url", "google maps url")
        # Places Google lost the details of have no name and 0,0, but their link may still name
        # the place or hold its coordinates.
        name = (
            _pick(location, "name", "business name")
            or _pick(properties, "title", "name")
            or _searched_text(url)
        )
        coordinates = _feature_coordinates(feature, location) or coordinates_from_url(url)
        note = _pick(properties, "comment", "note")
        if note.lower() in GOOGLE_NOTICES:
            note = ""
        if not name and not coordinates and not url:
            unreadable += 1
            continue
        rows.append(
            Row(
                list_name=list_name,
                name=name,
                note=note,
                url=url,
                address=_pick(location, "address"),
                lat=coordinates[0] if coordinates else None,
                lon=coordinates[1] if coordinates else None,
            )
        )
    return rows, unreadable


def _decode(data):
    # Takeout writes UTF-8, sometimes with a byte-order mark.
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise TakeoutError("not-text") from error


def _read_one(name, data, *, from_archive=False):
    """The places in one file. In an archive, files that turn out not to hold saved places are
    skipped; uploaded on their own, they're refused with the reason."""
    stem = PurePosixPath(name).stem
    try:
        if name.lower().endswith(".csv"):
            try:
                return read_list_csv(_decode(data), stem)
            except NotAList as error:
                raise TakeoutError("not-a-list") from error
        if name.lower().endswith((".json", ".geojson")):
            return read_saved_places_json(_decode(data), stem)
    except TakeoutError:
        if from_archive:
            return [], 0
        raise
    raise TakeoutError("unknown-type")


def _wanted(entry_name):
    """Files that may hold saved places. Takeout names its folders and files in the account's
    language ("Saved Places.json", "Αποθηκευμένα μέρη.json"...), so names aren't relied on:
    every CSV and JSON is looked at, and only Google Maps lists and GeoJSON are kept."""
    return PurePosixPath(entry_name).suffix.lower() in (".csv", ".json", ".geojson")


def _read_zip(data):
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise TakeoutError("bad-zip") from error
    entries = [info for info in archive.infolist() if _wanted(info.filename)]
    if not entries:
        raise TakeoutError("nothing-saved")
    # The sizes in the archive's directory are checked before anything is unpacked, and the
    # read is capped too, so a booby-trapped archive can't fill the server's memory.
    total = sum(info.file_size for info in entries)
    if total > MAX_UPLOAD_BYTES or any(info.file_size > MAX_ENTRY_BYTES for info in entries):
        raise TakeoutError("too-big")
    for info in sorted(entries, key=lambda item: item.filename):
        with archive.open(info) as handle:
            content = handle.read(MAX_ENTRY_BYTES + 1)
        if len(content) > MAX_ENTRY_BYTES:
            raise TakeoutError("too-big")
        yield info.filename, content


def read_upload(name, data):
    """Every saved place in an uploaded Takeout zip, list CSV or Saved Places JSON."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise TakeoutError("too-big")
    archive = name.lower().endswith(".zip")
    files = _read_zip(data) if archive else [(name, data)]
    rows, unreadable = [], 0
    for file_name, content in files:
        found, skipped = _read_one(file_name, content, from_archive=archive)
        rows.extend(found)
        unreadable += skipped
        if len(rows) > MAX_ROWS:
            raise TakeoutError("too-many")
    if not rows and not unreadable:
        raise TakeoutError("empty")
    return Reading(rows=rows, unreadable=unreadable)
